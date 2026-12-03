import time
from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine, async_sessionmaker

from ..config.base_config import config
from app.services.request_diagnostics import measure

DB_USER = config.DB_USER
DB_PASSWORD = config.DB_PASSWORD
DB_HOST = config.DB_HOST
DB_PORT = config.DB_PORT
DB_NAME = config.DB_NAME

DATABASE_URL = f"postgresql://{DB_USER}:{DB_PASSWORD}@{DB_HOST}:{DB_PORT}/{DB_NAME}"
ASYNC_DATABASE_URL = f"postgresql+asyncpg://{DB_USER}:{DB_PASSWORD}@{DB_HOST}:{DB_PORT}/{DB_NAME}"

class DiagnosticAsyncSession(AsyncSession):
    async def execute(self, *args, **kwargs):
        # Includes connection acquisition, driver execution and ORM materialization.
        with measure('db_execute'):
            return await super().execute(*args, **kwargs)


# Sync engine and session
engine = create_engine(DATABASE_URL, pool_pre_ping=True, hide_parameters=True, connect_args={"options": "-c timezone=UTC"})
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

# Async engine and session
async_engine = create_async_engine(
    ASYNC_DATABASE_URL,
    pool_pre_ping=True,
    hide_parameters=True,
    json_serializer=lambda obj: __import__("json").dumps(obj, ensure_ascii=False),
    connect_args={"server_settings": {"timezone": "UTC"}},
)
AsyncSessionLocal = async_sessionmaker(async_engine, class_=DiagnosticAsyncSession, expire_on_commit=False)

Base = declarative_base()


@event.listens_for(engine, "connect")
def _set_sync_connection_timezone(dbapi_connection, connection_record) -> None:  # noqa: ARG001
    with dbapi_connection.cursor() as cursor:
        cursor.execute("SET TIME ZONE 'UTC'")


def get_db():
    """Get database session for sync operations"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


async def get_async_db():
    """Get async database session"""
    async with AsyncSessionLocal() as session:
        yield session


async def init_db():
    """Initialize database tables"""
    async with async_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


async def close_db():
    """Close database connections"""
    await async_engine.dispose()


@event.listens_for(Engine, 'before_cursor_execute')
def _diagnostic_query_start(conn, cursor, statement, parameters, context, executemany):
    context._diagnostic_started = time.perf_counter()


@event.listens_for(Engine, 'after_cursor_execute')
def _diagnostic_query_end(conn, cursor, statement, parameters, context, executemany):
    from app.services.request_diagnostics import add_phase
    add_phase('db_driver', (time.perf_counter() - context._diagnostic_started) * 1000)


@event.listens_for(Engine, 'handle_error')
def _diagnostic_query_error(exception_context):
    context = exception_context.execution_context
    if context is not None and hasattr(context, '_diagnostic_started'):
        from app.services.request_diagnostics import add_phase
        add_phase('db_driver', (time.perf_counter() - context._diagnostic_started) * 1000)
