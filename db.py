import os
from typing import Any, Optional
import sqlalchemy
from sqlalchemy import text
from sqlalchemy.engine import URL
from dotenv import load_dotenv


class CloudPostgresClient:
    """
    Establishes a connection to PostgreSQL using lowercase .env credentials
    and executes raw SQL string commands.
    """

    def __init__(self, env_path: str = ".env"):
        load_dotenv(dotenv_path=env_path)

        self.pg_username = os.getenv("pg_username")
        self.pg_password = os.getenv("pg_password")
        self.pg_host = os.getenv("pg_host")
        self.pg_database = os.getenv("pg_database", "postgres")
        self.pg_port = int(os.getenv("pg_port", 5432))

        if not all([self.pg_username, self.pg_password, self.pg_host]):
            raise ValueError(
                "Missing required env variables: pg_username, pg_password, pg_host"
            )

        self.engine = None

    def connect(self):
        """Establishes the SQLAlchemy connection engine."""
        if self.engine:
            return

        connection_url = URL.create(
            drivername="postgresql+pg8000",
            username=self.pg_username,
            password=self.pg_password,
            host=self.pg_host,
            port=self.pg_port,
            database=self.pg_database,
        )

        self.engine = sqlalchemy.create_engine(
            connection_url,
            pool_size=5,
            max_overflow=2,
            pool_pre_ping=True,
        )

        # Verify connection
        with self.engine.connect() as conn:
            conn.execute(text("SELECT 1"))

    def execute_sql(self, query: str, params: Optional[dict[str, Any]] = None) -> list[dict[str, Any]] | int:
        """
        Executes a SQL string command and returns the output.
        - For SELECT / RETURNING queries: returns a list of row dicts.
        - For INSERT / UPDATE / DELETE / DDL: commits the transaction and returns affected row count.
        """
        if not self.engine:
            self.connect()

        with self.engine.begin() as conn:
            result = conn.execute(text(query), params or {})

            if result.returns_rows:
                return [dict(row) for row in result.mappings().all()]
            return result.rowcount

    def close(self):
        """Disposes the database connection pool."""
        if self.engine:
            self.engine.dispose()
            self.engine = None

