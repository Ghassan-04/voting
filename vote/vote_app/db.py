"""PostgreSQL access: one small connection pool, opened lazily so the service still starts
(and reports unhealthy) when the database is not up yet."""
from contextlib import contextmanager

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from .config import Config


class Database:
    def __init__(self, config: Config):
        conninfo = (
            f"host={config.postgres_host} port={config.postgres_port} dbname={config.postgres_db} "
            f"user={config.postgres_user} sslmode={config.postgres_sslmode} connect_timeout=5 "
            f"application_name=vote-service"
        )
        self._pool = ConnectionPool(
            conninfo,
            kwargs={"password": config.postgres_password, "row_factory": dict_row},
            min_size=1,
            max_size=config.postgres_pool_max,
            timeout=5,           # wait at most 5 s for a free connection
            open=False,
        )
        self._opened = False

    def _ensure_open(self):
        if not self._opened:
            self._pool.open(wait=False)
            self._opened = True

    @contextmanager
    def tx(self):
        """A transaction: commits when the block ends normally, rolls back on any exception."""
        self._ensure_open()
        with self._pool.connection() as conn:
            yield conn

    def ping(self) -> bool:
        with self.tx() as conn:
            conn.execute("SELECT 1")
        return True

    def close(self):
        if self._opened:
            self._pool.close()
