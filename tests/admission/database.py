"""The platform's PostgreSQL for tests (#95): one Testcontainers server per session holding the
schema in a template, and a fresh database made from it per test. Registered by tests/conftest.py
for every test, so it imports nothing but kp_admission of the release units."""

import uuid

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo
from testcontainers.community.postgres import PostgresContainer

from kp_admission import SCHEMA

TEMPLATE = "admission_template"


@pytest.fixture(scope="session")
def postgres():
    with PostgresContainer("postgres:17.10-alpine", driver=None) as container:
        url = container.get_connection_url()
        with psycopg.connect(url, autocommit=True) as conn:
            conn.execute(f"CREATE DATABASE {TEMPLATE}")
        with psycopg.connect(make_conninfo(url, dbname=TEMPLATE), autocommit=True) as conn:
            conn.execute(SCHEMA)
        yield url


async def fresh_database(postgres: str) -> str:
    name = f"test_{uuid.uuid4().hex[:12]}"
    async with await psycopg.AsyncConnection.connect(postgres, autocommit=True) as conn:
        await conn.execute(
            sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(
                sql.Identifier(name), sql.Identifier(TEMPLATE)
            )
        )
    return make_conninfo(postgres, dbname=name)
