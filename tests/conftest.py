import logging
import shutil
import uuid
from pathlib import Path

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo
from temporalio.testing import WorkflowEnvironment
from testcontainers.community.postgres import PostgresContainer

from kp_admission import SCHEMA
from kp_canonicalization.ports.clock import FakeClock
from kp_canonicalization.ports.object_store import DictObjectStore
from kp_canonicalization.ports.status_reporter import RecordingStatusReporter
from kp_canonicalization.profile import load_profile
from kp_canonicalization.stages import Ports, Runtime
from kp_canonicalization.workflow import SEARCH_ATTRIBUTES
from tests.d3 import fake_d3
from tests.summary import fake_llm
from tests.vlm import canned_vlm

DEV_PROFILE = Path(__file__).parent / "profiles" / "paper-pdf-dev.yaml"

pytest_plugins = ["tests.handoff_sides"]  # `handoff` and `source`, on the fake and on the api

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


@pytest.fixture
def root_logging(monkeypatch):
    """For a test of a command that configures the root logger: pytest gets its own back."""
    level = logging.root.level
    with monkeypatch.context() as patch:
        patch.setattr(logging.root, "handlers", [])  # basicConfig(force=True) closes its victims
        yield
    logging.root.setLevel(level)


@pytest.fixture
def ports() -> Ports:
    return Ports(
        store=DictObjectStore(),
        reporter=RecordingStatusReporter(),
        clock=FakeClock(),
        vlm=canned_vlm(),
        summary=fake_llm(),
        d3=fake_d3(),
    )


@pytest.fixture
async def client():
    """A Temporal dev server; tests using it are marked network."""
    async with await WorkflowEnvironment.start_local(
        dev_server_existing_path=shutil.which("temporal"),
        search_attributes=list(SEARCH_ATTRIBUTES.values()),
    ) as env:
        yield env.client


@pytest.fixture
def runtime() -> Runtime:
    return Runtime(profile=load_profile(DEV_PROFILE), build_id="test-r1", custody_bucket="kp-dev")
