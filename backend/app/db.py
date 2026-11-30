from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.pool import StaticPool


class Base(DeclarativeBase):
    pass


def make_engine(url: str, schema=None):
    if url.startswith("sqlite"):
        kw = {"connect_args": {"check_same_thread": False}}
        if url in ("sqlite://", "sqlite:///:memory:"):
            kw["poolclass"] = StaticPool
        return create_engine(url, **kw)
    if url.startswith(("postgres://", "postgresql://")):  # hosts hand out plain postgres URLs; SQLAlchemy needs the driver named
        url = "postgresql+psycopg://" + url.split("://", 1)[1]
    kw = {"connect_args": {"options": f"-csearch_path={schema}"}} if schema else {}  # one PostgreSQL schema per organisation
    return create_engine(url, pool_pre_ping=True, **kw)
