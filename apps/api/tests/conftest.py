import os
from collections.abc import Callable, Iterator
from pathlib import Path
from uuid import UUID

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from app.api_keys import create_personal_key, create_service_key
from app.database.dependencies import get_db
from app.models.user import User
from main import app

# The sweeper would use the app's own DATABASE_URL, not the test database.
os.environ["PERTURVIA_SWEEPER_ENABLED"] = "false"

API_DIR = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="session")
def db_engine() -> Iterator[Engine]:
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        # GitHub Actions sets CI; a skip there would leave CI green without testing PostgreSQL.
        if os.environ.get("CI"):
            pytest.fail("TEST_DATABASE_URL must be set in CI")
        pytest.skip("TEST_DATABASE_URL is not set")

    # Tests truncate tables, so refuse anything that could be a real database.
    test_url = make_url(url)
    if not (test_url.database or "").endswith("_test"):
        raise RuntimeError("TEST_DATABASE_URL must name a database ending in '_test'")
    database_url = os.environ.get("DATABASE_URL")
    if database_url:
        app_url = make_url(database_url)
        same_database = (test_url.host, test_url.port or 5432, test_url.database) == (
            app_url.host,
            app_url.port or 5432,
            app_url.database,
        )
        if same_database:
            raise RuntimeError("TEST_DATABASE_URL must not point to the DATABASE_URL database")

    with pytest.MonkeyPatch.context() as monkeypatch:
        # migrations/env.py reads its connection URL from DATABASE_URL.
        monkeypatch.setenv("DATABASE_URL", url)
        command.upgrade(Config(str(API_DIR / "alembic.ini")), "head")

    engine = create_engine(url, pool_pre_ping=True)
    yield engine
    engine.dispose()


@pytest.fixture
def db_session_factory(db_engine: Engine) -> sessionmaker[Session]:
    # Clean before each test so leftovers from an aborted run can't leak in.
    with db_engine.begin() as connection:
        connection.execute(text("TRUNCATE spans, traces, tool_traces, agents, api_keys, users"))

    return sessionmaker(bind=db_engine)


@pytest.fixture
def client(db_session_factory: sessionmaker[Session]) -> Iterator[TestClient]:
    def override_get_db():
        db = db_session_factory()

        try:
            yield db
        finally:
            db.close()

    previous_override = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = override_get_db
    yield TestClient(app)

    if previous_override is None:
        del app.dependency_overrides[get_db]
    else:
        app.dependency_overrides[get_db] = previous_override


@pytest.fixture
def service_headers(db_session_factory: sessionmaker[Session]) -> dict[str, str]:
    """The headers of a request from the website, acting for nobody."""
    with db_session_factory() as db:
        return {"Authorization": f"Bearer {create_service_key(db, 'web')}"}


@pytest.fixture
def create_user(db_session_factory: sessionmaker[Session]) -> Callable[..., UUID]:
    """Save a user and return their id."""

    def create(username: str, provider_user_id: str | None = None) -> UUID:
        with db_session_factory() as db:
            user = User(
                provider="github",
                provider_user_id=provider_user_id or username,
                display_name=username,
            )
            db.add(user)
            db.commit()
            return user.id

    return create


@pytest.fixture
def ann(create_user: Callable[..., UUID], service_headers: dict[str, str]) -> dict[str, str]:
    """The headers of a request from the website, acting for Ann."""
    return {**service_headers, "X-Perturvia-User-Id": str(create_user("ann"))}


@pytest.fixture
def bob(create_user: Callable[..., UUID], service_headers: dict[str, str]) -> dict[str, str]:
    """The headers of a request from the website, acting for Bob."""
    return {**service_headers, "X-Perturvia-User-Id": str(create_user("bob"))}


@pytest.fixture
def personal_key(
    db_session_factory: sessionmaker[Session],
) -> Callable[[dict[str, str]], str]:
    """Create a personal key for the user in these headers."""

    def create(headers: dict[str, str]) -> str:
        user_id = UUID(headers["X-Perturvia-User-Id"])
        with db_session_factory() as db:
            _, key = create_personal_key(db, db.get_one(User, user_id), "laptop")
        return key

    return create


@pytest.fixture
def act_for_a_user(client: TestClient, ann: dict[str, str]) -> None:
    """Send every request as the website acting for one user."""
    client.headers.update(ann)
