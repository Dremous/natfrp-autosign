"""SQLite 持久化：账号、签到记录、运行日志与设置。"""

from __future__ import annotations

import sqlite3
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterable

from .timeutil import now_iso, now_utc


def _like_pattern(keyword: str) -> str:
    """把关键字转成 SQL LIKE 子串模式，转义 % _ \\，配合 ESCAPE '\\' 使用。"""
    escaped = keyword.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    remark TEXT NOT NULL DEFAULT '',
    username TEXT NOT NULL,
    password_enc TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    last_run_at TEXT,
    last_status TEXT,
    last_message TEXT,
    last_reward TEXT,
    last_days INTEGER,
    last_traffic TEXT,
    last_sign_total TEXT,
    signed_date TEXT
);

CREATE TABLE IF NOT EXISTS records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER NOT NULL,
    account_name TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT NOT NULL,
    duration_ms INTEGER NOT NULL,
    trigger TEXT NOT NULL,
    status TEXT NOT NULL,
    message TEXT NOT NULL,
    reward TEXT,
    days INTEGER,
    traffic TEXT,
    sign_total TEXT
);
CREATE INDEX IF NOT EXISTS idx_records_account ON records(account_id, id DESC);

CREATE TABLE IF NOT EXISTS logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    account_id INTEGER,
    level TEXT NOT NULL,
    message TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

ACCOUNT_COLUMNS = {
    "remark",
    "username",
    "password_enc",
    "enabled",
    "updated_at",
    "last_run_at",
    "last_status",
    "last_message",
    "last_reward",
    "last_days",
    "last_traffic",
    "last_sign_total",
    "signed_date",
}

MAX_LOGS = 2000

# 签到记录自动清理：默认保留 90 天、最多 5000 条；每写入 50 条触发一次
DEFAULT_RECORD_RETENTION_DAYS = 90
DEFAULT_RECORD_MAX_COUNT = 5000
RECORD_CLEANUP_EVERY = 50


class Database:
    def __init__(
        self,
        path: Path,
        *,
        record_retention_days: int = DEFAULT_RECORD_RETENTION_DAYS,
        record_max_count: int = DEFAULT_RECORD_MAX_COUNT,
    ) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.record_retention_days = max(0, int(record_retention_days))
        self.record_max_count = max(0, int(record_max_count))
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._conn.executescript(SCHEMA)
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ── 内部工具 ─────────────────────────────────────────────
    @staticmethod
    def _rows(rows: Iterable[sqlite3.Row]) -> list[dict[str, Any]]:
        return [dict(row) for row in rows]

    def _execute(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            cursor = self._conn.execute(sql, params)
            self._conn.commit()
            return cursor

    # ── 账号 ─────────────────────────────────────────────────
    def list_accounts(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM accounts ORDER BY id ASC").fetchall()
        return self._rows(rows)

    def get_account(self, account_id: int) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM accounts WHERE id = ?", (account_id,)
            ).fetchone()
        return dict(row) if row else None

    def create_account(
        self,
        remark: str,
        username: str,
        password_enc: str,
        enabled: bool = True,
    ) -> int:
        now = now_iso()
        cursor = self._execute(
            "INSERT INTO accounts (remark, username, password_enc, enabled, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (remark, username, password_enc, 1 if enabled else 0, now, now),
        )
        return int(cursor.lastrowid)

    def update_account(self, account_id: int, **fields: Any) -> bool:
        updates = {key: value for key, value in fields.items() if key in ACCOUNT_COLUMNS}
        if not updates:
            return False
        updates.setdefault("updated_at", now_iso())
        columns = ", ".join(f"{key} = ?" for key in updates)
        params = tuple(updates.values()) + (account_id,)
        cursor = self._execute(f"UPDATE accounts SET {columns} WHERE id = ?", params)
        return cursor.rowcount > 0

    def reset_account_stats(self, account_id: int) -> None:
        self._execute(
            "UPDATE accounts SET last_run_at = NULL, last_status = NULL, last_message = NULL, "
            "last_reward = NULL, last_days = NULL, last_traffic = NULL, last_sign_total = NULL, "
            "signed_date = NULL WHERE id = ?",
            (account_id,),
        )

    def delete_account(self, account_id: int) -> bool:
        cursor = self._execute("DELETE FROM accounts WHERE id = ?", (account_id,))
        return cursor.rowcount > 0

    # ── 签到记录 ─────────────────────────────────────────────
    def add_record(
        self,
        *,
        account_id: int,
        account_name: str,
        started_at: str,
        finished_at: str,
        duration_ms: int,
        trigger: str,
        status: str,
        message: str,
        reward: str = "",
        days: int | None = None,
        traffic: str = "",
        sign_total: str = "",
    ) -> int:
        cursor = self._execute(
            "INSERT INTO records (account_id, account_name, started_at, finished_at, duration_ms, "
            "trigger, status, message, reward, days, traffic, sign_total) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                account_id,
                account_name,
                started_at,
                finished_at,
                int(duration_ms),
                trigger,
                status,
                message,
                reward,
                days,
                traffic,
                sign_total,
            ),
        )
        record_id = int(cursor.lastrowid)
        if record_id % RECORD_CLEANUP_EVERY == 0:
            self.cleanup_records()
        return record_id

    def cleanup_records(
        self,
        retention_days: int | None = None,
        max_count: int | None = None,
        *,
        now: datetime | None = None,
    ) -> int:
        """按保留天数与最大条数清理历史签到记录，返回删除条数。

        任一参数为 0 表示关闭该维度，两者均为 0 时不清理；now 仅供测试注入。
        """
        days = (
            self.record_retention_days
            if retention_days is None
            else max(0, int(retention_days))
        )
        limit = (
            self.record_max_count if max_count is None else max(0, int(max_count))
        )
        if days <= 0 and limit <= 0:
            return 0
        removed = 0
        with self._lock:
            if days > 0:
                cutoff = ((now or now_utc()) - timedelta(days=days)).isoformat(
                    timespec="seconds"
                )
                cursor = self._conn.execute(
                    "DELETE FROM records WHERE started_at < ?", (cutoff,)
                )
                removed += max(0, cursor.rowcount)
            if limit > 0:
                cursor = self._conn.execute(
                    "DELETE FROM records WHERE id NOT IN "
                    "(SELECT id FROM records ORDER BY id DESC LIMIT ?)",
                    (limit,),
                )
                removed += max(0, cursor.rowcount)
            if removed:
                self._conn.commit()
        return removed

    def get_record(self, record_id: int) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM records WHERE id = ?", (record_id,)
            ).fetchone()
        return dict(row) if row else None

    def list_records(
        self,
        *,
        account_id: int | None = None,
        status: str | None = None,
        limit: int = 20,
        offset: int = 0,
        since: str | None = None,
        q: str | None = None,
    ) -> tuple[list[dict[str, Any]], int]:
        clauses: list[str] = []
        params: list[Any] = []
        if account_id is not None:
            clauses.append("account_id = ?")
            params.append(account_id)
        if status:
            clauses.append("status = ?")
            params.append(status)
        if since:
            clauses.append("started_at >= ?")
            params.append(since)
        if q:
            like = _like_pattern(q)
            clauses.append(
                "(message LIKE ? ESCAPE '\\' OR account_name LIKE ? ESCAPE '\\' "
                "OR reward LIKE ? ESCAPE '\\')"
            )
            params.extend([like, like, like])
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock:
            total = int(
                self._conn.execute(
                    f"SELECT COUNT(*) AS c FROM records {where}", tuple(params)
                ).fetchone()["c"]
            )
            rows = self._conn.execute(
                f"SELECT * FROM records {where} ORDER BY id DESC LIMIT ? OFFSET ?",
                tuple(params) + (int(limit), int(offset)),
            ).fetchall()
        return self._rows(rows), total

    def latest_record(self) -> dict[str, Any] | None:
        records, _ = self.list_records(limit=1)
        return records[0] if records else None

    # ── 日志 ─────────────────────────────────────────────────
    def add_log(self, level: str, message: str, account_id: int | None = None) -> int:
        cursor = self._execute(
            "INSERT INTO logs (ts, account_id, level, message) VALUES (?, ?, ?, ?)",
            (now_iso(), account_id, level.upper(), message),
        )
        if int(cursor.lastrowid) % 50 == 0:
            self._execute(
                "DELETE FROM logs WHERE id NOT IN (SELECT id FROM logs ORDER BY id DESC LIMIT ?)",
                (MAX_LOGS,),
            )
        return int(cursor.lastrowid)

    def list_logs(
        self,
        *,
        level: str | None = None,
        after_id: int | None = None,
        limit: int = 200,
        q: str | None = None,
    ) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 500))
        params: list[Any] = []
        clauses: list[str] = []
        if level:
            clauses.append("level = ?")
            params.append(level.upper())
        if q:
            clauses.append("message LIKE ? ESCAPE '\\'")
            params.append(_like_pattern(q))
        if after_id is not None:
            clauses.append("id > ?")
            params.append(int(after_id))
            where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            with self._lock:
                rows = self._conn.execute(
                    f"SELECT * FROM logs {where} ORDER BY id ASC LIMIT ?",
                    tuple(params) + (limit,),
                ).fetchall()
            return self._rows(rows)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM logs {where} ORDER BY id DESC LIMIT ?",
                tuple(params) + (limit,),
            ).fetchall()
        return list(reversed(self._rows(rows)))

    def clear_logs(self) -> None:
        self._execute("DELETE FROM logs")

    # ── 设置 ─────────────────────────────────────────────────
    def get_settings(self) -> dict[str, str]:
        with self._lock:
            rows = self._conn.execute("SELECT key, value FROM settings").fetchall()
        return {row["key"]: row["value"] for row in rows}

    def set_settings(self, updates: dict[str, Any]) -> None:
        if not updates:
            return
        with self._lock:
            for key, value in updates.items():
                if isinstance(value, bool):
                    value = "1" if value else "0"
                self._conn.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (key, str(value)),
                )
            self._conn.commit()