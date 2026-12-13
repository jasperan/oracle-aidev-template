"""Oracle Database connection pool management."""

import os
from collections.abc import Iterator
from contextlib import contextmanager

import oracledb

# Return CLOB columns as str (not LOB handles) so results are usable and JSON-serializable.
oracledb.defaults.fetch_lobs = False

# Connection config from environment.
# No password default is shipped: ORACLE_PWD must be set explicitly, otherwise the
# pool refuses to connect instead of authenticating with a published credential.
HOST = os.getenv("ORACLE_HOST", "localhost")
PORT = int(os.getenv("ORACLE_PORT", "1521"))
SERVICE = os.getenv("ORACLE_SERVICE", "FREEPDB1")
USER = os.getenv("ORACLE_USER", "system")
PASSWORD = os.getenv("ORACLE_PWD")

DSN = f"{HOST}:{PORT}/{SERVICE}"

# Module-level pool (initialized lazily)
_pool: oracledb.ConnectionPool | None = None


def get_pool() -> oracledb.ConnectionPool:
    """Get or create the connection pool."""
    global _pool
    if not PASSWORD:
        raise RuntimeError(
            "ORACLE_PWD is not set. Set a strong database password in the environment "
            "or in .env (see .env.example) before starting the app."
        )
    if _pool is None:
        _pool = oracledb.create_pool(
            user=USER,
            password=PASSWORD,
            dsn=DSN,
            min=2,
            max=10,
            increment=1,
        )
    return _pool


def close_pool() -> None:
    """Close the connection pool."""
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None


@contextmanager
def get_connection() -> Iterator[oracledb.Connection]:
    """Get a connection from the pool (context manager)."""
    pool = get_pool()
    conn = pool.acquire()
    try:
        yield conn
    finally:
        pool.release(conn)


def check_health() -> dict:
    """Quick health check against the database."""
    try:
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM DUAL")
                cur.fetchone()
                return {"status": "healthy", "dsn": DSN}
    except Exception as e:
        return {"status": "unhealthy", "dsn": DSN, "error": str(e)}
