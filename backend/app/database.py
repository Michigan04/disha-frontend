from urllib.parse import urlparse

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import NullPool

from .config import get_settings


def _make_engine():
    settings = get_settings()
    url = settings.database_url
    connect_args = {
        "connect_timeout": 10,
        # Detect a dead connection quickly (a serverless instance can be frozen
        # for minutes), instead of hanging until the function times out.
        "keepalives": 1, "keepalives_idle": 30, "keepalives_interval": 10, "keepalives_count": 3,
        "tcp_user_timeout": 10_000,
    }
    # A transaction-mode pooler (Neon's "-pooler" host, PgBouncer) does not keep
    # server-side prepared statements between transactions, so do not create any.
    if "-pooler" in (urlparse(url.replace("+psycopg", "")).hostname or "") or settings.use_null_pool:
        connect_args["prepare_threshold"] = None
    if settings.use_null_pool:
        return create_engine(url, poolclass=NullPool, connect_args=connect_args)
    # A small pool: a warm serverless instance reuses its connection and skips the
    # TLS and authentication handshake. Recycled after a minute so a connection
    # left over from a frozen instance is replaced rather than pinged.
    return create_engine(url, pool_pre_ping=True, pool_size=settings.db_pool_size, max_overflow=settings.db_max_overflow,
                         pool_recycle=60 if settings.db_pool_size <= 2 else 1800, connect_args=connect_args)


engine = _make_engine()
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# ---------- Per-request memo ----------
# services/records.py keeps small tables ("memo:" keys) for the length of one
# request. A write may change them, so forget them after every flush.
# (Responses are not cached across requests: on serverless instances the extra
# version lookups cost more than they saved. Fast reads come from the indexes
# instead; see alembic/versions/20261219_c3e7a1f0b912_read_path_indexes.py.)

@event.listens_for(Session, "after_flush")
def _flushed(session, _ctx):
    for key in [k for k in session.info if isinstance(k, str) and k.startswith("memo:")]:
        del session.info[key]
