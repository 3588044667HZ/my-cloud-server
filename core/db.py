"""SQLite 生命周期：连接管理 + alembic 迁移。

- 每个插件一个独立库（core.db 属核心平台自身）。
- 迁移统一走 alembic：每个库对应一个 migrations 目录（含 env.py + versions/），
  在 enable 时执行 `upgrade head`。初始版本使用 CREATE TABLE IF NOT EXISTS，
  保证对从 mock-server 拷贝来的存量库同样幂等。
"""
import os
import sqlite3
import threading
import time

from alembic import command
from alembic.config import Config as AlembicConfig

from flask import g, has_request_context

_local = threading.local()


def connect(db_path):
    """打开一个 SQLite 连接（WAL + 外键）。"""
    conn = sqlite3.connect(db_path, timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA busy_timeout=15000')
    # 首次切到 WAL 或其它连接正持有锁时，PRAGMA 可能立即返回 database is locked；
    # 旧版 SQLite（如 Python 3.10 自带的 3.39）对 busy_timeout 处理不一致，这里显式重试。
    for attempt in range(6):
        try:
            conn.execute('PRAGMA journal_mode=WAL')
            break
        except sqlite3.OperationalError as exc:
            if 'locked' not in str(exc).lower() or attempt == 5:
                conn.close()
                raise
            time.sleep(0.05 * (attempt + 1))
    conn.execute('PRAGMA foreign_keys=ON')
    return conn


def _conn_key(db_path):
    return f'_db_{abs(hash(db_path))}'


def get_conn(db_path):
    """按请求缓存连接；请求上下文外用线程本地连接（scripts / worker 线程）。"""
    key = _conn_key(db_path)
    if has_request_context():
        conn = getattr(g, key, None)
        if conn is None:
            conn = connect(db_path)
            setattr(g, key, conn)
        return conn
    conn = getattr(_local, key, None)
    if conn is None:
        conn = connect(db_path)
        setattr(_local, key, conn)
    return conn


def close_all(exc=None):
    """teardown：关闭本请求打开的全部 SQLite 连接。"""
    for key in list(g.__dict__.keys()):
        if key.startswith('_db_'):
            conn = g.__dict__.pop(key)
            try:
                conn.close()
            except Exception:
                pass


def close_local():
    """关闭当前线程的线程本地连接（脚本收尾用）。"""
    for key in list(vars(_local).keys()):
        if key.startswith('_db_'):
            conn = getattr(_local, key, None)
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
                delattr(_local, key)


def run_migrations(db_path, migrations_dir):
    """对指定库执行 alembic upgrade head。

    migrations_dir 必须包含 env.py 与 versions/。env.py 从 alembic 配置读取
    sqlalchemy.url 与 script_location，由本函数注入。
    """
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    cfg = AlembicConfig()
    cfg.set_main_option('script_location', migrations_dir)
    cfg.set_main_option('sqlalchemy.url', f'sqlite:///{db_path}')
    command.upgrade(cfg, 'head')


def stamp_head(db_path, migrations_dir):
    """把存量库标记为已迁移（不执行 DDL），用于从 mock-server 拷贝的 notes.db。"""
    cfg = AlembicConfig()
    cfg.set_main_option('script_location', migrations_dir)
    cfg.set_main_option('sqlalchemy.url', f'sqlite:///{db_path}')
    command.stamp(cfg, 'head')


def ensure_tables(db_path, migrations_dir, expected_tables):
    """幂等兜底：alembic 版本声称已迁移但关键表缺失（存量异常库）时自愈。

    触发条件：如旧版本迁移脚本被修改、表被误删等，导致 alembic_version 已记录 head
    而实际表不存在。修复方式：清空版本标记并重跑迁移——所有迁移使用
    CREATE TABLE / CREATE INDEX IF NOT EXISTS，重跑不破坏现有表与数据。
    """
    if not expected_tables:
        return
    conn = sqlite3.connect(db_path)
    try:
        existing = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    finally:
        conn.close()
    missing = expected_tables - existing
    if not missing:
        return
    print(f'[db] 检测到异常库：缺少表 {sorted(missing)}，重置迁移标记并重跑迁移')
    conn = sqlite3.connect(db_path)
    try:
        conn.execute('DROP TABLE IF EXISTS alembic_version')
        conn.commit()
    finally:
        conn.close()
    run_migrations(db_path, migrations_dir)


def reset_version_if_stale(db_path, expected_tables):
    """迁移前置自愈：版本声称已迁移但关键表缺失 → 先清版本，再从基版本重跑。

    必须在 run_migrations 之前调用：后续版本的迁移可能依赖早期版本建的表
    （如 0002 在 file_refs 上建索引），若只有版本记录而没有表，直接升级会报错。
    """
    if not expected_tables or not os.path.isfile(db_path):
        return
    conn = sqlite3.connect(db_path)
    try:
        existing = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if 'alembic_version' in existing and (expected_tables - existing):
            print(f'[db] 检测到异常库：缺少表 {sorted(expected_tables - existing)}，重置迁移标记')
            conn.execute('DROP TABLE alembic_version')
            conn.commit()
    finally:
        conn.close()


def dict_row(row):
    """sqlite3.Row → dict。"""
    return dict(row) if row is not None else None
