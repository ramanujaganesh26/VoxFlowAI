"""Pytest fixtures providing isolated SQLite test databases and FastAPI TestClient."""

from collections.abc import Generator
from datetime import datetime, timezone
from pathlib import Path
import sys
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

BACKEND_ROOT = Path(__file__).resolve().parent.parent
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.config import Settings, get_settings
from app.database import Base, build_engine, get_db, init_db
from app.main import create_app
from app.seed import seed_default_businesses


FIXED_NOW_IST = datetime(2026, 12, 7, 9, 0, tzinfo=ZoneInfo("Asia/Kolkata"))  # Monday 09:00 IST
FIXED_NOW_UTC = FIXED_NOW_IST.astimezone(timezone.utc)


@pytest.fixture()
def fixed_now_utc() -> datetime:
    """Deterministic clock pinned to Monday 2026-12-07 09:00 IST in UTC."""
    return FIXED_NOW_UTC


@pytest.fixture()
def db_engine(tmp_path: Path) -> Generator[Engine, None, None]:
    """File-backed SQLite WAL engine per test for realistic transactional behavior."""
    db_file = tmp_path / "test_voxflow.db"
    engine = build_engine(f"sqlite:///{db_file.as_posix()}")
    init_db(engine)
    yield engine
    Base.metadata.drop_all(bind=engine)
    engine.dispose()


@pytest.fixture()
def db_session(db_engine: Engine) -> Generator[Session, None, None]:
    """Seeded SQLAlchemy session."""
    TestSession = sessionmaker(bind=db_engine, autoflush=False, autocommit=False, expire_on_commit=False)
    with TestSession() as session:
        seed_default_businesses(session, default_timezone="Asia/Kolkata")
        yield session


@pytest.fixture()
def api_client(tmp_path: Path, db_engine: Engine) -> Generator[TestClient, None, None]:
    """FastAPI TestClient wired to isolated seeded SQLite DB."""
    TestSession = sessionmaker(bind=db_engine, autoflush=False, autocommit=False, expire_on_commit=False)
    with TestSession() as seed_session:
        seed_default_businesses(seed_session, default_timezone="Asia/Kolkata")

    app = create_app()

    def override_get_db() -> Generator[Session, None, None]:
        with TestSession() as session:
            yield session

    def override_settings() -> Settings:
        return Settings(
            database_url=f"sqlite:///{(tmp_path / 'test_voxflow.db').as_posix()}",
            seed_demo_data=False,
            default_timezone="Asia/Kolkata",
            default_business_slug="aarogya-clinic",
            require_admin_auth=False,
            admin_api_key="",
        )

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_settings] = override_settings

    with TestClient(app) as client:
        yield client
