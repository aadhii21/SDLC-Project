"""Engine + session factory. Synchronous SQLAlchemy on purpose: every query
here is short, FastAPI runs sync endpoints in its threadpool, and LangGraph
nodes call services through `session_scope()` -- one transaction per unit of
work, committed or rolled back as a whole."""
from contextlib import contextmanager
from typing import Iterator, Optional

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from config.settings import settings


class Base(DeclarativeBase):
    pass


_engine: Optional[Engine] = None
_session_factory: Optional[sessionmaker] = None


def configure(database_url: Optional[str] = None) -> Engine:
    """(Re)bind the engine -- called lazily, or explicitly by tests."""
    global _engine, _session_factory
    url = database_url or settings.database_url
    kwargs = {"pool_pre_ping": True, "future": True}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
    _engine = create_engine(url, **kwargs)
    _session_factory = sessionmaker(bind=_engine, expire_on_commit=False)
    return _engine


def get_engine() -> Engine:
    if _engine is None:
        configure()
    return _engine


@contextmanager
def session_scope() -> Iterator[Session]:
    if _session_factory is None:
        configure()
    session = _session_factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def get_session() -> Iterator[Session]:
    """FastAPI dependency."""
    with session_scope() as session:
        yield session
