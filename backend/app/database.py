import os
from pathlib import Path
from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.orm import declarative_base, sessionmaker

# --- Environment & Application Configuration ---
BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def _normalize_database_url(raw_url: str) -> str:
    """Normalize Render/Heroku postgres:// URLs to SQLAlchemy psycopg3 driver URLs."""
    if raw_url.startswith("postgres://"):
        return "postgresql+psycopg://" + raw_url[len("postgres://") :]
    if raw_url.startswith("postgresql://"):
        return "postgresql+psycopg://" + raw_url[len("postgresql://") :]
    return raw_url


class Settings:
    """Centralized settings loaded from backend/.env or cloud DATABASE_URL."""

    PROJECT_NAME: str = "Prabandh AI"
    VERSION: str = "1.0.0"

    ENV_DATABASE_URL: str = os.getenv("DATABASE_URL", "").strip()
    MYSQL_HOST: str = os.getenv("MYSQL_HOST", "localhost")
    MYSQL_PORT: int = int(os.getenv("MYSQL_PORT", "3306"))
    MYSQL_USER: str = os.getenv("MYSQL_USER", "root")
    MYSQL_PASSWORD: str = os.getenv("MYSQL_PASSWORD", "")
    MYSQL_DB: str = os.getenv("MYSQL_DB", "ai_retail_analyst")

    @property
    def DATABASE_URL(self) -> str:
        if self.ENV_DATABASE_URL:
            return _normalize_database_url(self.ENV_DATABASE_URL)
        from urllib.parse import quote_plus

        pwd = quote_plus(self.MYSQL_PASSWORD)
        return (
            f"mysql+pymysql://{self.MYSQL_USER}:{pwd}"
            f"@{self.MYSQL_HOST}:{self.MYSQL_PORT}/{self.MYSQL_DB}?charset=utf8mb4"
        )

    @property
    def IS_MYSQL(self) -> bool:
        return self.DATABASE_URL.startswith("mysql")

    @property
    def SERVER_URL(self) -> str:
        from urllib.parse import quote_plus

        pwd = quote_plus(self.MYSQL_PASSWORD)
        return (
            f"mysql+pymysql://{self.MYSQL_USER}:{pwd}"
            f"@{self.MYSQL_HOST}:{self.MYSQL_PORT}/?charset=utf8mb4"
        )

    DATA_DIR: Path = (BASE_DIR / os.getenv("DATA_DIR", "../data")).resolve()
    MODEL_DIR: Path = (BASE_DIR / os.getenv("MODEL_DIR", "./saved_models")).resolve()


settings = Settings()
settings.DATA_DIR.mkdir(parents=True, exist_ok=True)
settings.MODEL_DIR.mkdir(parents=True, exist_ok=True)


# --- Database Engine, Session Factory & Schema Bootstrap ---
def ensure_database_exists() -> None:
    """Create the target MySQL database if using MySQL and it does not already exist."""
    if not settings.IS_MYSQL:
        return
    server_engine = create_engine(settings.SERVER_URL, pool_pre_ping=True)
    with server_engine.connect() as conn:
        conn.execute(
            text(
                f"CREATE DATABASE IF NOT EXISTS `{settings.MYSQL_DB}` "
                "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
            )
        )
        conn.commit()
    server_engine.dispose()


_db_url = settings.DATABASE_URL
_engine_kwargs = (
    {"connect_args": {"check_same_thread": False}}
    if _db_url.startswith("sqlite")
    else {"pool_pre_ping": True, "pool_recycle": 1800}
)
engine = create_engine(_db_url, **_engine_kwargs)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


def get_db():
    """FastAPI dependency yielding a scoped SQLAlchemy session per request."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
