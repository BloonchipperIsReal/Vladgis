"""PostgreSQL/PostGIS connection helpers for VladGis."""

import os
from contextlib import contextmanager
from pathlib import Path

import psycopg2

BASE_DIR = Path(__file__).resolve().parents[1]


@contextmanager
def get_connection():
    """Yield a connection and always commit/rollback and close it."""
    conn = psycopg2.connect(
        host=os.getenv("DB_HOST", "localhost"),
        port=int(os.getenv("DB_PORT", "5432")),
        dbname=os.getenv("DB_NAME", "vladivostok"),
        user=os.getenv("DB_USER", "postgres"),
        password=os.getenv("DB_PASSWORD", "postgres"),
        connect_timeout=10,
    )
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def execute_sql_file(relative_path: str) -> None:
    """Execute a project SQL file in one transaction."""
    sql_path = BASE_DIR / relative_path
    if not sql_path.is_file():
        raise FileNotFoundError(f"SQL file not found: {sql_path}")

    sql_text = sql_path.read_text(encoding="utf-8")
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql_text)


def create_tables() -> None:
    execute_sql_file("sql/01_schema.sql")


if __name__ == "__main__":
    create_tables()
    print("PostGIS schema is ready in database vladivostok.")
