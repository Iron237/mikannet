"""SQLAlchemy 引擎与会话(SQLite WAL,单进程单写者)。"""
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import settings


class Base(DeclarativeBase):
    pass


def _migrate_legacy_db() -> None:
    """项目改名 mikanarr→mikannet:把旧库文件名(含 -wal/-shm 边车)自动迁到新名,
    老部署无缝续用同一份数据。幂等:新库已存在或旧库不存在时跳过。须在建 engine 前跑。"""
    new = settings.db_path                       # …/mikannet.db
    legacy = new.with_name("mikanarr.db")
    if new.exists() or not legacy.exists():
        return
    for suffix in ("", "-wal", "-shm"):
        src = legacy.with_name(legacy.name + suffix)
        if src.exists():
            src.rename(new.with_name(new.name + suffix))
    import logging
    logging.getLogger(__name__).info("数据库改名迁移:%s → %s", legacy.name, new.name)


_migrate_legacy_db()

engine = create_engine(
    f"sqlite:///{settings.db_path}",
    connect_args={"check_same_thread": False, "timeout": 30},
)


@event.listens_for(engine, "connect")
def _set_sqlite_pragma(dbapi_connection, _record) -> None:
    cur = dbapi_connection.cursor()
    # 不用 WAL:生产是 Windows Docker 的绑定挂载(./data/mikannet→/config),WAL 的 -wal/-shm
    # 依赖 mmap 共享内存,gRPC-FUSE/virtiofs 上不可靠 → 小事务留在 -wal 里,容器重启后丢失
    # (表现:改完 kind/设置等"成功"但重启回滚)。DELETE 回滚日志无需共享内存,绑定挂载上持久可靠。
    cur.execute("PRAGMA journal_mode=DELETE")
    cur.execute("PRAGMA synchronous=FULL")
    cur.execute("PRAGMA busy_timeout=30000")   # 单写者:写锁竞争时最多等 30s 而非立即 BUSY
    cur.execute("PRAGMA foreign_keys=ON")
    cur.close()


SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def get_db() -> Iterator[Session]:
    """FastAPI 依赖。"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@contextmanager
def db_session() -> Iterator[Session]:
    """后台任务(scheduler/engine)用。"""
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def init_db() -> None:
    """建表(开发期 create_all;首个发布版前冻结为 alembic 迁移)。"""
    from app import models  # noqa: F401  确保模型已注册

    Base.metadata.create_all(engine)
    _migrate_columns()
    _migrate_bangumi_nullable_mikan()
    with engine.begin() as conn:
        for index in models.DETAIL_INDEXES:
            index.create(conn, checkfirst=True)


def _migrate_columns() -> None:
    """create_all 不会给已有表加列,轻量列迁移在此处补。"""
    additions = {
        "subscription": [("poll_mode", "VARCHAR(12) NOT NULL DEFAULT 'auto'"),
                         ("pinned_guids", "JSON DEFAULT '[]'"),
                         ("blocked_guids", "JSON DEFAULT '[]'"),
                         ("episode_offset", "INTEGER DEFAULT 0"),
                         ("last_poll_ok", "BOOLEAN DEFAULT 1"),
                         ("last_poll_error", "TEXT"),
                         ("last_poll_summary", "JSON"),
                         ("follow_baseline_guids", "JSON"),
                         ("release_filter", "JSON")],
        "bangumi": [("watch_record", "JSON"),
                    ("air_weekday", "INTEGER"),
                    ("air_date", "VARCHAR(32)"),
                    ("season_number", "INTEGER DEFAULT 1"),
                    ("ep_start", "INTEGER DEFAULT 1"),   # bangumi 首话编号(续作连续计数)
                    ("anidb_aid", "INTEGER"),
                    ("anidb_synced_at", "DATETIME"),
                    ("kind", "VARCHAR(8) DEFAULT 'TV'"),   # SQLAlchemy 存 Enum 名:TV/MOVIE/OVA
                    ("auto_best", "BOOLEAN DEFAULT 0"),
                    ("kind_manual", "BOOLEAN DEFAULT 0"),
                    ("auto_mode", "VARCHAR(24) DEFAULT 'fill_upgrade'"),
                    ("collection_group_id", "VARCHAR(64)"),
                    ("auto_scan_at", "DATETIME"),          # 上次智能扫描时间
                    ("auto_scan_result", "JSON"),          # 上次扫描摘要(状态卡)
                    ("bd_owned", "BOOLEAN DEFAULT 0"),
                    ("auto_download_disabled", "BOOLEAN DEFAULT 0")],
        "torrent": [("stalled_since", "DATETIME"),
                    ("last_progress", "FLOAT DEFAULT 0"),
                    ("progress_at", "DATETIME"),
                    ("is_preview", "BOOLEAN DEFAULT 0")],
        "episode": [("anidb_eid", "INTEGER"),
                    ("bgmtv_ep_id", "INTEGER")],   # bgm.tv 章节 id(收视进度回写)
        "video_file": [("subgroup", "VARCHAR(128)"),
                       ("source", "VARCHAR(32)"),
                       ("color_depth", "VARCHAR(8)"),
                       ("hdr", "VARCHAR(16)"),
                       ("original_name", "VARCHAR(1024)"),
                       ("is_preferred", "BOOLEAN DEFAULT 0")],
        "bd_release": [("manual_import", "BOOLEAN DEFAULT 0")],
        "bd_extra": [("video_codec", "VARCHAR(32)"),
                     ("color_depth", "VARCHAR(8)"),
                     ("hdr", "VARCHAR(16)"),
                     ("bitrate", "INTEGER"),
                     ("audio_tracks", "JSON DEFAULT '[]'"),
                     ("subtitle_tracks", "JSON DEFAULT '[]'"),
                     ("duration", "FLOAT"),
                     ("track_no", "INTEGER"),
                     ("track_title", "VARCHAR(512)")],
    }
    added: set[tuple[str, str]] = set()
    with engine.connect() as conn:
        for table, cols in additions.items():
            existing = {r[1] for r in conn.exec_driver_sql(f"PRAGMA table_info({table})")}
            for name, ddl in cols:
                if name not in existing:
                    conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")
                    added.add((table, name))
        # 从“已购买即停自动下载”的旧模型迁移到独立策略。只在首次加列时复制一次，
        # 后续用户即使取消“停止自动获取”也不会被下一次启动重新打开。
        if ("bangumi", "auto_download_disabled") in added:
            conn.exec_driver_sql(
                "UPDATE bangumi SET auto_download_disabled = 1 WHERE bd_owned = 1")
        conn.commit()
        _migrate_episode_type(conn)
        if ("torrent", "is_preview") in added:
            _backfill_preview(conn)


def _backfill_preview(conn) -> None:
    """新增 is_preview 列后,把标题明显带「先行」的旧种子回填为先行(幂等,只置位不清零)。

    发布日兜底(早于官方开播日)只对新入库条目生效;老库这里按标题一次性补,足够覆盖
    「先行版/先行配信」这类明确标注的历史条目。
    """
    conn.exec_driver_sql(
        "UPDATE torrent SET is_preview = 1 "
        "WHERE is_preview = 0 AND (title_raw LIKE '%先行%' OR title_raw LIKE '%先行配信%')")
    conn.commit()


def _migrate_bangumi_nullable_mikan() -> None:
    """bangumi.mikan_bangumi_id 由 NOT NULL 改为可空(本地导入按 bgm.tv 匹配,无蜜柑 ID)。

    SQLite 不能直接 ALTER 掉 NOT NULL,须重建表。用独立 sqlite3 连接控制事务:
    PRAGMA foreign_keys 须在事务外设置;重建保留 bangumi.id(子表 subscription/episode
    的外键引用 id,值不变 → 引用仍有效)。幂等:已可空则跳过。DELETE 回滚日志下原子安全。
    """
    import sqlite3

    con = sqlite3.connect(settings.db_path)
    con.isolation_level = None   # 关闭隐式事务,手动 BEGIN/COMMIT
    try:
        cur = con.cursor()
        col = next((r for r in cur.execute("PRAGMA table_info(bangumi)")
                    if r[1] == "mikan_bangumi_id"), None)
        if not col or int(col[3]) == 0:   # 表不存在 或 notnull 标志已为 0
            return
        ddl = cur.execute("SELECT sql FROM sqlite_master "
                          "WHERE type='table' AND name='bangumi'").fetchone()[0]
        if "mikan_bangumi_id INTEGER NOT NULL" not in ddl:
            import logging
            logging.getLogger(__name__).warning(
                "跳过 bangumi 可空迁移:未在 DDL 找到预期的 NOT NULL 子句")
            return
        new_ddl = (ddl.replace("mikan_bangumi_id INTEGER NOT NULL", "mikan_bangumi_id INTEGER")
                      .replace("CREATE TABLE bangumi", "CREATE TABLE _bangumi_new", 1))
        cur.execute("PRAGMA journal_mode=DELETE")
        cur.execute("PRAGMA foreign_keys=OFF")
        cur.execute("BEGIN")
        cur.execute(new_ddl)
        cur.execute("INSERT INTO _bangumi_new SELECT * FROM bangumi")   # 同列序,直接整表复制
        cur.execute("DROP TABLE bangumi")
        cur.execute("ALTER TABLE _bangumi_new RENAME TO bangumi")
        cur.execute("CREATE UNIQUE INDEX ix_bangumi_mikan_bangumi_id ON bangumi (mikan_bangumi_id)")
        cur.execute("COMMIT")
        cur.execute("PRAGMA foreign_keys=ON")
    finally:
        con.close()


def _migrate_episode_type(conn) -> None:
    """剧集类型枚举重整(ADR-0003):旧名 → 新名。SQLAlchemy 以 Enum 成员名持久化。

    EP→REGULAR、SP→SPECIAL;旧作品级 OVA/MOVIE 在番剧内无干净映射,归 SPECIAL(几乎不存在)。
    番剧本身的形态由新增的 bangumi.kind 表达。幂等:只动旧值。
    """
    remap = {"EP": "REGULAR", "SP": "SPECIAL", "OVA": "SPECIAL", "MOVIE": "SPECIAL"}
    existing = {r[0] for r in conn.exec_driver_sql("SELECT DISTINCT type FROM episode")}
    for old, new in remap.items():
        if old in existing:
            conn.exec_driver_sql("UPDATE episode SET type = ? WHERE type = ?", (new, old))
    conn.commit()
