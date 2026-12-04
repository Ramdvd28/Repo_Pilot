import os
from pathlib import Path
from typing import AsyncGenerator
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.pool import NullPool
from sqlalchemy import text
from app.core.config import settings


class Base(DeclarativeBase):
    pass


# Track whether pgvector is available in the connected database
_pgvector_available = False


def pgvector_available() -> bool:
    """Returns True if the connected database has pgvector enabled."""
    return _pgvector_available


def set_pgvector_available(available: bool) -> None:
    """Explicitly updates pgvector availability flag (useful for testing)."""
    global _pgvector_available
    _pgvector_available = available


def is_serverless_env() -> bool:
    """Returns True if running in a serverless function environment (e.g. Vercel, AWS Lambda)."""
    return bool(
        os.environ.get("VERCEL")
        or os.environ.get("VERCEL_ENV")
        or os.environ.get("AWS_LAMBDA_FUNCTION_NAME")
    )


def _get_sqlite_url() -> str:
    if is_serverless_env():
        return "sqlite+aiosqlite:////tmp/repopilot.db"
    storage_dir = Path("storage").resolve()
    storage_dir.mkdir(parents=True, exist_ok=True)
    return f"sqlite+aiosqlite:///{storage_dir / 'repopilot.db'}"


def _create_engine_and_session(url: str):
    if url.startswith("sqlite"):
        eng = create_async_engine(
            url,
            echo=False,
            connect_args={"check_same_thread": False}
        )
    else:
        # Managed PostgreSQL configuration (Neon / PgBouncer compatible)
        connect_args = {"timeout": 15.0 if is_serverless_env() else 10.0}
        # PgBouncer transaction-mode poolers (-pooler) do not support session-scoped prepared statements
        if "-pooler" in url:
            connect_args["statement_cache_size"] = 0

        if is_serverless_env():
            # For serverless microVM containers (Vercel/Lambda), NullPool prevents connection leaks
            # across frozen/recycled instances, and timeout=15 allows managed databases (e.g. Neon)
            # sufficient headroom to resume from compute suspension.
            eng = create_async_engine(
                url,
                echo=False,
                poolclass=NullPool,
                connect_args=connect_args
            )
        else:
            eng = create_async_engine(
                url,
                echo=False,
                pool_pre_ping=True,
                pool_recycle=300,
                connect_args=connect_args
            )

    session_factory = async_sessionmaker(
        bind=eng,
        class_=AsyncSession,
        expire_on_commit=False,
        autocommit=False,
        autoflush=False
    )
    return eng, session_factory


engine, AsyncSessionLocal = _create_engine_and_session(settings.async_database_url)
_db_initialized = False


async def _setup_pgvector(conn) -> bool:
    """Enable pgvector extension on PostgreSQL."""
    try:
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        return True
    except Exception as e:
        print(f"[Database] pgvector extension not available: {e}")
        return False


async def _ensure_pgvector_schema(conn, dimensions: int) -> None:
    """Ensure embedding columns and vector similarity index exist on code_chunks."""
    try:
        await conn.execute(text(
            f"ALTER TABLE code_chunks ADD COLUMN IF NOT EXISTS embedding vector({dimensions})"
        ))
        await conn.execute(text(
            "ALTER TABLE code_chunks ADD COLUMN IF NOT EXISTS embedding_model VARCHAR(100)"
        ))

        # Prefer HNSW cosine similarity index (no training phase required); fall back gracefully
        try:
            await conn.execute(text(
                "CREATE INDEX IF NOT EXISTS idx_code_chunks_embedding "
                "ON code_chunks USING hnsw (embedding vector_cosine_ops)"
            ))
        except Exception as idx_err:
            print(f"[Database] HNSW index creation skipped ({idx_err}); trying IVFFlat fallback")
            try:
                await conn.execute(text(
                    "CREATE INDEX IF NOT EXISTS idx_code_chunks_embedding "
                    "ON code_chunks USING ivfflat (embedding vector_cosine_ops) WITH (lists = 100)"
                ))
            except Exception as ivf_err:
                print(f"[Database] Vector index creation skipped: {ivf_err}")
    except Exception as e:
        print(f"[Database] Embedding column setup deferred: {e}")


async def init_db() -> None:
    global engine, AsyncSessionLocal, _db_initialized, _pgvector_available
    is_serverless = is_serverless_env()
    current_url = settings.async_database_url

    if is_serverless and current_url.startswith("sqlite"):
        print(
            "[Database] WARNING: Running on Vercel serverless with ephemeral SQLite at /tmp/repopilot.db. "
            "Repository records will NOT survive across separate function instances or cold starts. "
            "Please configure a persistent managed PostgreSQL database (DATABASE_URL or POSTGRES_URL) "
            "in your Vercel project environment variables."
        )

    try:
        # Import models so Base.metadata is fully populated with all tables
        import app.models  # noqa: F401
        # Use direct unpooled connection for schema/extension DDL when configured (Neon best practice)
        ddl_url = settings.direct_async_database_url
        use_separate_ddl_engine = (
            not current_url.startswith("sqlite")
            and ddl_url
            and ddl_url != current_url
        )
        ddl_engine = _create_engine_and_session(ddl_url)[0] if use_separate_ddl_engine else engine
        try:
            async with ddl_engine.begin() as conn:
                # Setup pgvector before creating tables (PostgreSQL only)
                if not current_url.startswith("sqlite"):
                    _pgvector_available = await _setup_pgvector(conn)

                await conn.run_sync(Base.metadata.create_all)

                # Ensure columns & HNSW cosine index exist for both fresh & pre-existing DBs
                if _pgvector_available:
                    dim = settings.EMBEDDING_DIMENSIONS or 768
                    await _ensure_pgvector_schema(conn, dim)
        finally:
            if use_separate_ddl_engine:
                await ddl_engine.dispose()

        _db_initialized = True
        if _pgvector_available:
            print(f"[Database] pgvector enabled — semantic RAG with {settings.EMBEDDING_DIMENSIONS}-dim vectors")
        else:
            mode = "SQLite" if current_url.startswith("sqlite") else "PostgreSQL (no pgvector)"
            print(f"[Database] Running with {mode} — TF-IDF fallback retrieval")

    except Exception as e:
        if is_serverless:
            print(
                f"[Database] CRITICAL: Failed to connect or initialize managed PostgreSQL on Vercel: {e}. "
                f"Ephemeral SQLite fallback is strictly prohibited in serverless mode to prevent cross-instance data loss. "
                f"Please verify DATABASE_URL or POSTGRES_URL in your Vercel project settings."
            )
            raise
        else:
            # If connection to PostgreSQL failed in local development, fallback to local persistent SQLite
            if not current_url.startswith("sqlite"):
                print(f"[Database] Local PostgreSQL connection failed ({e}). Falling back to local SQLite database...")
                sqlite_url = _get_sqlite_url()
                engine, AsyncSessionLocal = _create_engine_and_session(sqlite_url)
                _pgvector_available = False
                async with engine.begin() as conn:
                    await conn.run_sync(Base.metadata.create_all)
                _db_initialized = True
                print("[Database] Successfully initialized fallback local SQLite database.")
            else:
                raise


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    global _db_initialized
    if not _db_initialized:
        try:
            await init_db()
        except Exception as e:
            print(f"[Database] Warning: auto init_db in get_db encountered: {e}")
    async with AsyncSessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()
