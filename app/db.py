"""Thin database layer: SQLAlchemy engine + pandas helpers (SQLite or PostgreSQL)."""
import pandas as pd
from sqlalchemy import create_engine, inspect, text

from .config import DATABASE_URL

_kwargs = {"pool_pre_ping": True}
if DATABASE_URL.startswith("sqlite"):
    _kwargs["connect_args"] = {"check_same_thread": False}
engine = create_engine(DATABASE_URL, **_kwargs)


def write(name: str, df: pd.DataFrame) -> None:
    df.to_sql(name, engine, if_exists="replace", index=False)


def read(sql: str, params: dict | None = None) -> pd.DataFrame:
    with engine.connect() as conn:
        return pd.read_sql(text(sql), conn, params=params or {})


def execute(sql: str, params: dict | None = None) -> None:
    with engine.begin() as conn:
        conn.execute(text(sql), params or {})


def has_table(name: str) -> bool:
    return inspect(engine).has_table(name)


def has_data() -> bool:
    return has_table("exceptions") and has_table("settlements")
