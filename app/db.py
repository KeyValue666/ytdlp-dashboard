"""用户设置持久化。

只保存用户偏好，绝不保存：Cookie 内容、yt-dlp 原始 JSON、视频流 URL、解析结果。
SQL 全部使用参数化语句，不拼接任何用户输入。

表结构通过 ``schema_version`` 表管理版本，迁移函数必须幂等：
新增表 / 字段时把 ``SCHEMA_VERSION`` 加一，并在 ``_MIGRATIONS`` 追加迁移。
"""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from typing import Any, Callable

from .config import CONFIG
from .logging import elapsed_ms, get_logger, log_event

_log = get_logger("db")

KEY_AUDIO_DIR = "audio_dir"
KEY_VIDEO_DIR = "video_dir"
KEY_FILENAME_RULE = "filename_rule"
KEY_COOKIES_DEFAULT = "cookies_default"
KEY_CHROME_PROFILE = "chrome_profile"
KEY_ALLOWED_ROOTS = "allowed_roots"

# 值均为字符串；allowed_roots 用 os.pathsep 分隔。
DEFAULTS: dict[str, str] = {
    KEY_AUDIO_DIR: CONFIG.default_audio_dir,
    KEY_VIDEO_DIR: CONFIG.default_video_dir,
    KEY_FILENAME_RULE: "title",  # title=清理后的标题 / song=推测曲名
    KEY_COOKIES_DEFAULT: "0",
    KEY_CHROME_PROFILE: "",
    KEY_ALLOWED_ROOTS: "",  # 空表示使用服务端配置种子
}

_WRITABLE_KEYS = frozenset(DEFAULTS)

# 当前 schema 版本。1 = 初始 settings 表；后续迁移在此递增。
SCHEMA_VERSION = 1


class StoreError(RuntimeError):
    pass


def _mysql_connect():
    try:
        import pymysql  # type: ignore
    except ImportError as exc:  # pragma: no cover - 仅在启用 MySQL 时触发
        raise StoreError(
            "已配置 MySQL 后端但未安装 PyMySQL，请执行：pip install -r requirements-mysql.txt"
        ) from exc
    return pymysql.connect(
        host=CONFIG.mysql_host,
        port=CONFIG.mysql_port,
        user=CONFIG.mysql_user,
        password=CONFIG.mysql_password,
        database=CONFIG.mysql_database,
        charset="utf8mb4",
        autocommit=True,
        connect_timeout=5,
    )


# ---------------------------------------------------------------- 迁移
def _migrate_v1_sqlite(conn: sqlite3.Connection) -> None:
    """v1：用户设置表。"""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS settings ("
        "  key TEXT PRIMARY KEY,"
        "  value TEXT NOT NULL,"
        "  updated_at REAL NOT NULL"
        ")"
    )


def _migrate_v1_mysql(conn) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "CREATE TABLE IF NOT EXISTS settings ("
            "  `key` VARCHAR(191) NOT NULL PRIMARY KEY,"
            "  `value` TEXT NOT NULL,"
            "  `updated_at` DOUBLE NOT NULL"
            ") CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
        )


# 版本号 -> 迁移函数。新增迁移只追加，不改历史项。
_MIGRATIONS: dict[int, Callable[..., None]] = {
    1: _migrate_v1_sqlite,
}
_MYSQL_MIGRATIONS: dict[int, Callable[..., None]] = {
    1: _migrate_v1_mysql,
}


def _run_sqlite_migrations(conn: sqlite3.Connection) -> int:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_version ("
        "  id INTEGER PRIMARY KEY,"
        "  version INTEGER NOT NULL"
        ")"
    )
    row = conn.execute("SELECT version FROM schema_version WHERE id = 1").fetchone()
    current = int(row[0]) if row else 0
    for version in range(current + 1, SCHEMA_VERSION + 1):
        migrate = _MIGRATIONS.get(version)
        if migrate is None:
            raise StoreError(f"缺少 SQLite schema 迁移：v{version}")
        migrate(conn)
        conn.execute(
            "INSERT INTO schema_version(id, version) VALUES(1, ?) "
            "ON CONFLICT(id) DO UPDATE SET version = excluded.version",
            (version,),
        )
        log_event(_log, logging.INFO, "db.migration_applied", backend="sqlite", version=version)
    return max(current, SCHEMA_VERSION)


def _run_mysql_migrations(conn) -> int:
    with conn.cursor() as cur:
        cur.execute(
            "CREATE TABLE IF NOT EXISTS schema_version ("
            "  id INT NOT NULL PRIMARY KEY,"
            "  version INT NOT NULL"
            ") CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
        )
        cur.execute("SELECT version FROM schema_version WHERE id = 1")
        row = cur.fetchone()
        current = int(row[0]) if row else 0
        for version in range(current + 1, SCHEMA_VERSION + 1):
            migrate = _MYSQL_MIGRATIONS.get(version)
            if migrate is None:
                raise StoreError(f"缺少 MySQL schema 迁移：v{version}")
            migrate(conn)
            cur.execute(
                "INSERT INTO schema_version(id, version) VALUES(1, %s) "
                "ON DUPLICATE KEY UPDATE version = VALUES(version)",
                (version,),
            )
            log_event(_log, logging.INFO, "db.migration_applied", backend="mysql", version=version)
    return max(current, SCHEMA_VERSION)


class SettingsStore:
    """SQLite（默认）与 MySQL 8（可选）的统一薄封装。"""

    def __init__(self) -> None:
        self.backend = CONFIG.db_backend
        self.schema_version = 0
        self._lock = threading.Lock()
        if self.backend not in {"sqlite", "mysql"}:
            raise StoreError(f"不支持的数据库后端：{self.backend}（可选值：sqlite / mysql）")
        try:
            self._init_schema()
        except StoreError as exc:
            log_event(_log, logging.ERROR, "db.init_failed", backend=self.backend, error=str(exc))
            raise

    # ---------- schema ----------
    def _init_schema(self) -> None:
        started = time.perf_counter()
        if self.backend == "sqlite":
            CONFIG.db_path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(str(CONFIG.db_path), timeout=5)
            try:
                conn.execute("PRAGMA journal_mode=WAL")
                self.schema_version = _run_sqlite_migrations(conn)
                conn.commit()
            finally:
                conn.close()
        else:
            conn = _mysql_connect()
            try:
                self.schema_version = _run_mysql_migrations(conn)
            finally:
                conn.close()
        log_event(
            _log, logging.INFO, "db.ready",
            backend=self.backend,
            target=str(CONFIG.db_path) if self.backend == "sqlite" else
            f"{CONFIG.mysql_host}:{CONFIG.mysql_port}/{CONFIG.mysql_database}",
            user=CONFIG.mysql_user if self.backend == "mysql" else None,
            schema=self.schema_version,
            expected=SCHEMA_VERSION,
            ms=elapsed_ms(started),
        )

    def _seed(self) -> None:
        """首次启动时把默认设置写入数据库（MySQL 无 UPSERT 种子时用）。"""
        existing = self._raw_all()
        for key, value in DEFAULTS.items():
            if key not in existing:
                self.set(key, value)

    # ---------- 内部读写 ----------
    def _raw_all(self) -> dict[str, str]:
        if self.backend == "sqlite":
            conn = sqlite3.connect(str(CONFIG.db_path), timeout=5)
            try:
                rows = conn.execute("SELECT key, value FROM settings").fetchall()
                return {str(k): str(v) for k, v in rows}
            finally:
                conn.close()
        conn = _mysql_connect()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT `key`, `value` FROM settings")
                return {str(k): str(v) for k, v in cur.fetchall()}
        finally:
            conn.close()

    def set(self, key: str, value: str) -> None:
        if key not in _WRITABLE_KEYS:
            log_event(_log, logging.WARNING, "db.set_rejected", key=key)
            raise StoreError("非法设置项")
        now = time.time()
        with self._lock:
            if self.backend == "sqlite":
                conn = sqlite3.connect(str(CONFIG.db_path), timeout=5)
                try:
                    conn.execute(
                        "INSERT INTO settings(key, value, updated_at) VALUES(?, ?, ?) "
                        "ON CONFLICT(key) DO UPDATE SET value=excluded.value, "
                        "updated_at=excluded.updated_at",
                        (key, str(value), now),
                    )
                    conn.commit()
                finally:
                    conn.close()
            else:
                conn = _mysql_connect()
                try:
                    with conn.cursor() as cur:
                        cur.execute(
                            "INSERT INTO settings(`key`, `value`, `updated_at`) VALUES(%s, %s, %s) "
                            "ON DUPLICATE KEY UPDATE `value`=VALUES(`value`), "
                            "`updated_at`=VALUES(`updated_at`)",
                            (key, str(value), now),
                        )
                finally:
                    conn.close()
        log_event(_log, logging.DEBUG, "db.set", key=key, value=value)

    def get_all(self) -> dict[str, Any]:
        raw = self._raw_all()
        merged = dict(DEFAULTS)
        for key in _WRITABLE_KEYS:
            if key in raw:
                merged[key] = raw[key]
        return merged

    def update(self, values: dict[str, str]) -> dict[str, Any]:
        for key, value in values.items():
            self.set(key, value)
        return self.get_all()
