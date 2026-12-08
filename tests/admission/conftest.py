"""Testcontainers PostgreSQL and Temporal for the admission core (#95). Each test gets a fresh
database made from the template that `postgres` (tests/admission/database.py) holds the schema
in; the Temporal server is shared, so tests use their own request IDs."""

import asyncio

import psycopg
import pytest
from temporalio.client import Client
from testcontainers.core.container import DockerContainer

from kp_admission.dispatcher import SEARCH_ATTRIBUTES
from tests.admission.authz_fake import UNGRANTABLE
from tests.admission.database import fresh_database


@pytest.fixture(autouse=True)
def pep_asks_only_what_the_model_can_grant():
    """A real provider (#115, #86) denies every check that model-1 grants no such subject, so a
    PEP asking one fails here; authz_fake.OUTSIDE_THE_MODEL names the ones a ruling allows."""
    UNGRANTABLE.clear()
    yield
    asked = sorted(set(UNGRANTABLE))
    assert not asked, f"model-1 (src/kp_admission/authz.zed) grants none of {asked}"


@pytest.fixture
async def dsn(postgres) -> str:
    return await fresh_database(postgres)


@pytest.fixture
async def conn(dsn):
    async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as connection:
        yield connection


@pytest.fixture(scope="session")
def temporal_server():
    """The Temporal CLI dev server (Server 1.32.0), with the workflow's search attributes. It runs
    in a container, unlike tests/conftest.py's, so a test can pause it."""
    attributes = [f"--search-attribute={key.name}=Keyword" for key in SEARCH_ATTRIBUTES.values()]
    container = (
        DockerContainer("temporalio/temporal:1.9.1")
        .with_command(["server", "start-dev", "--ip", "0.0.0.0", "--headless", *attributes])
        .with_exposed_ports(7233)
    )
    with container:
        yield container


@pytest.fixture
def temporal_address(temporal_server) -> str:
    host = temporal_server.get_container_host_ip().replace("localhost", "127.0.0.1")
    return f"{host}:{temporal_server.get_exposed_port(7233)}"


@pytest.fixture
async def temporal(temporal_address) -> Client:
    for _ in range(100):
        try:
            client = await Client.connect(temporal_address)
            await client.count_workflows()
            return client
        except RuntimeError:  # not listening yet
            await asyncio.sleep(0.2)
    raise TimeoutError(f"no Temporal server at {temporal_address}")
