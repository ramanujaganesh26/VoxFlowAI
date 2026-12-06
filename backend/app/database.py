"""SQLAlchemy 2.0 database engine and SQLite concurrency configuration."""

from collections.abc import Generator
from pathlib import Path

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.engine import make_url
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import BACKEND_DIR, get_settings


class Base(DeclarativeBase):
    """Declarative base class for all ORM models."""


def _ensure_sqlite_directory(database_url: str) -> str:
    """Ensure parent folder exists for file-backed SQLite URLs."""
    url = make_url(database_url)
    if url.drivername.startswith("sqlite") and url.database and url.database != ":memory:":
        db_path = Path(url.database)
        if not db_path.is_absolute():
            db_path = (BACKEND_DIR / db_path).resolve()
            url = url.set(database=str(db_path))
        db_path.parent.mkdir(parents=True, exist_ok=True)
        return url.render_as_string(hide_password=False)
    return database_url


def build_engine(database_url: str) -> Engine:
    """Create a SQLAlchemy engine tuned for safe SQLite transactions."""
    resolved_url = _ensure_sqlite_directory(database_url)
    url = make_url(resolved_url)
    is_sqlite = url.drivername.startswith("sqlite")
    is_memory = is_sqlite and (url.database in (None, "", ":memory:"))

    connect_args = {"check_same_thread": False} if is_sqlite else {}
    engine_kwargs: dict = {
        "echo": False,
        "future": True,
        "connect_args": connect_args,
    }
    if is_memory:
        engine_kwargs["poolclass"] = StaticPool

    engine = create_engine(resolved_url, **engine_kwargs)

    if is_sqlite:

        @event.listens_for(engine, "connect")
        def _configure_sqlite_connection(dbapi_connection, _connection_record) -> None:
            # Disable sqlite3 implicit BEGIN so SQLAlchemy controls transaction boundaries.
            dbapi_connection.isolation_level = None
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA busy_timeout=5000")
            if not is_memory:
                cursor.execute("PRAGMA journal_mode=WAL")
                cursor.execute("PRAGMA synchronous=NORMAL")
            cursor.close()

        @event.listens_for(engine, "begin")
        def _begin_immediate(conn) -> None:
            # Acquire write-intent lock immediately to prevent read-modify-write races.
            conn.exec_driver_sql("BEGIN IMMEDIATE")

    return engine


settings = get_settings()
engine = build_engine(settings.database_url)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def _apply_sqlite_column_migrations(target_engine: Engine) -> None:
    """Safely add newly introduced columns on existing SQLite tables without data loss."""
    if not str(target_engine.url).startswith("sqlite"):
        return
    required_columns: dict[str, list[tuple[str, str]]] = {
        "call_sessions": [
            ("silence_retry_count", "INTEGER NOT NULL DEFAULT 0"),
            ("last_call_status", "VARCHAR(32)"),
            ("duration_seconds", "INTEGER"),
            ("is_real_telephone_call", "BOOLEAN NOT NULL DEFAULT 0"),
        ],
        "conversation_turns": [
            ("stt_latency_ms", "INTEGER"),
            ("llm_latency_ms", "INTEGER"),
            ("tts_latency_ms", "INTEGER"),
        ],
    }
    with target_engine.begin() as conn:
        for table_name, columns in required_columns.items():
            existing = {
                row[1]
                for row in conn.exec_driver_sql(f"PRAGMA table_info({table_name})").fetchall()
            }
            for col_name, col_def in columns:
                if col_name not in existing:
                    conn.exec_driver_sql(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_def}")


def init_db(target_engine: Engine | None = None) -> None:
    """Create all database tables if they do not yet exist and apply lightweight migrations."""
    import app.models  # noqa: F401  # Ensure ORM models are registered on Base.metadata

    resolved_engine = target_engine or engine
    Base.metadata.create_all(bind=resolved_engine)
    _apply_sqlite_column_migrations(resolved_engine)


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a scoped SQLAlchemy session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
