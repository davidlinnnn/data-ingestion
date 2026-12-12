"""The one-off actions of a first deployment, each a Job of the chart (#541): apply the schema or a
named migration, prepare the custody bucket, register Temporal's search attributes. Argo CD may
run a Job again on any sync, so a second run changes nothing and exits 0."""

import asyncio
import json
import os
import shutil
import uuid

import boto3
import psycopg
import pytest
from botocore.config import Config
from botocore.exceptions import ClientError
from psycopg import sql
from psycopg.conninfo import make_conninfo
from temporalio.api.enums.v1 import IndexedValueType
from temporalio.api.operatorservice.v1 import (
    AddSearchAttributesRequest,
    ListSearchAttributesRequest,
)
from temporalio.testing import WorkflowEnvironment

from kp_admission.cli import main
from kp_admission.dispatcher import SEARCH_ATTRIBUTES
from kp_admission.setup import LIFECYCLE_RULE, MIGRATIONS


def empty_database(postgres: str) -> str:
    name = f"empty_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(postgres, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    return make_conninfo(postgres, dbname=name)


def shape(dsn: str) -> list:
    """What a run could change: every column of every table and index, and the database's
    settings."""
    with psycopg.connect(dsn) as conn:
        columns = conn.execute(
            "SELECT table_schema, table_name, column_name, data_type, column_default, is_nullable"
            " FROM information_schema.columns WHERE table_schema IN ('public', 'authz')"
            " ORDER BY 1, 2, 3"
        ).fetchall()
        indexes = conn.execute(
            "SELECT schemaname, indexname, indexdef FROM pg_indexes"
            " WHERE schemaname IN ('public', 'authz') ORDER BY 1, 2"
        ).fetchall()
        settings = conn.execute(
            "SELECT setconfig FROM pg_db_role_setting s JOIN pg_database d ON d.oid = s.setdatabase"
            " WHERE d.datname = current_database()"
        ).fetchall()
    return [columns, indexes, settings]


@pytest.mark.docker
def test_apply_schema_fills_an_empty_database_once_and_then_changes_nothing(
    postgres, dsn, monkeypatch, capsys
):
    target = empty_database(postgres)
    monkeypatch.setenv("KP_ADMISSION_DATABASE_URL", target)

    assert main(["apply-schema"]) == 0
    assert json.loads(capsys.readouterr().out) == {"schema": "applied"}
    applied = shape(target)
    # the tables and indexes of the tests' template, which holds schema.sql; a database's own
    # settings are not copied from a template, so they are checked here
    assert applied[:2] == shape(dsn)[:2]
    assert applied[2] == [(["transaction_timeout=60s", "idle_in_transaction_session_timeout=30s"],)]

    assert main(["apply-schema"]) == 0
    assert json.loads(capsys.readouterr().out) == {"schema": "present"}
    assert shape(target) == applied


@pytest.mark.docker
def test_apply_schema_refuses_a_database_that_holds_part_of_the_schema(
    postgres, monkeypatch, capsys
):
    target = empty_database(postgres)
    with psycopg.connect(target, autocommit=True) as conn:
        conn.execute("CREATE TABLE batch (batch_id text PRIMARY KEY)")
    monkeypatch.setenv("KP_ADMISSION_DATABASE_URL", target)
    before = shape(target)

    assert main(["apply-schema"]) == 1
    err = capsys.readouterr().err
    assert "holds part of the schema" in err and "document" in err  # a missing table is named
    assert shape(target) == before


@pytest.mark.docker
def test_a_named_migration_runs_again_without_changing_anything(dsn, monkeypatch, capsys):
    monkeypatch.setenv("KP_ADMISSION_DATABASE_URL", dsn)
    before = shape(dsn)
    for _ in range(2):
        assert main(["apply-schema", "--migration", "0008-handoff-kept-offer.sql"]) == 0
        assert json.loads(capsys.readouterr().out) == {"migration": "0008-handoff-kept-offer.sql"}
    assert shape(dsn) == before  # the template holds 0008's columns already


@pytest.mark.docker
def test_an_unknown_migration_exits_2_naming_the_ones_there_are(dsn, monkeypatch, capsys):
    monkeypatch.setenv("KP_ADMISSION_DATABASE_URL", dsn)
    assert main(["apply-schema", "--migration", "0099-nothing.sql"]) == 2
    err = capsys.readouterr().err
    assert "0099-nothing.sql" in err and "0008-handoff-kept-offer.sql" in err
    assert "0001-remove-protocol-as-built.sql" in MIGRATIONS


# The bucket's actions need no database: the Job runs with the bucket owner's credentials only.


@pytest.fixture
def s3_env(monkeypatch):
    if not os.environ.get("KP_S3_ENDPOINT"):
        pytest.skip("KP_S3_ENDPOINT not set; start tests/s3/compose.yaml")
    bucket = f"setup-{uuid.uuid4().hex[:10]}"
    monkeypatch.setenv("KP_S3_BUCKET", bucket)
    monkeypatch.delenv("KP_ADMISSION_DATABASE_URL", raising=False)
    client = boto3.client(
        "s3",
        endpoint_url=os.environ["KP_S3_ENDPOINT"],
        aws_access_key_id=os.environ["AWS_ACCESS_KEY_ID"],
        aws_secret_access_key=os.environ["AWS_SECRET_ACCESS_KEY"],
        region_name=os.environ.get("AWS_REGION", "us-east-1"),
        config=Config(s3={"addressing_style": "path"}),
    )
    yield client, bucket
    try:
        client.delete_bucket_lifecycle(Bucket=bucket)
        client.delete_bucket(Bucket=bucket)
    except ClientError:
        pass


@pytest.mark.s3
def test_prepare_bucket_creates_it_with_the_probe_rule_and_then_changes_nothing(s3_env, capsys):
    client, bucket = s3_env
    assert main(["prepare-bucket"]) == 0
    assert json.loads(capsys.readouterr().out) == {"bucket": "created", "lifecycle": "set"}
    assert client.get_bucket_lifecycle_configuration(Bucket=bucket)["Rules"] == [LIFECYCLE_RULE]

    assert main(["prepare-bucket"]) == 0
    assert json.loads(capsys.readouterr().out) == {"bucket": "present", "lifecycle": "present"}


@pytest.mark.s3
def test_prepare_bucket_keeps_the_rules_it_does_not_own(s3_env, capsys):
    client, bucket = s3_env
    client.create_bucket(Bucket=bucket)
    other = {
        "ID": "keep-me",
        "Filter": {"Prefix": "elsewhere/"},
        "Status": "Enabled",
        "Expiration": {"Days": 7},
    }
    client.put_bucket_lifecycle_configuration(
        Bucket=bucket, LifecycleConfiguration={"Rules": [other]}
    )
    assert main(["prepare-bucket"]) == 0
    assert json.loads(capsys.readouterr().out) == {"bucket": "present", "lifecycle": "set"}
    rules = client.get_bucket_lifecycle_configuration(Bucket=bucket)["Rules"]
    assert sorted(rules, key=lambda r: r["ID"]) == [other, LIFECYCLE_RULE]


@pytest.mark.s3
@pytest.mark.parametrize("status", ["Enabled", "Suspended"])
def test_prepare_bucket_refuses_a_bucket_that_ever_kept_versions(s3_env, capsys, status):
    """A delete there only adds a marker: content a Source deleted would stay (deployment
    document § 3)."""
    client, bucket = s3_env
    client.create_bucket(Bucket=bucket)
    client.put_bucket_versioning(Bucket=bucket, VersioningConfiguration={"Status": "Enabled"})
    if status == "Suspended":
        client.put_bucket_versioning(Bucket=bucket, VersioningConfiguration={"Status": status})
    assert main(["prepare-bucket"]) == 1
    assert f"versioning is {status}" in capsys.readouterr().err


def test_prepare_bucket_without_storage_settings_exits_2(monkeypatch, capsys):
    for name in ("KP_S3_ENDPOINT", "KP_S3_BUCKET", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
        monkeypatch.delenv(name, raising=False)
    assert main(["prepare-bucket"]) == 2
    assert "KP_S3_ENDPOINT" in capsys.readouterr().err


@pytest.fixture
async def bare_temporal(monkeypatch):
    """A Temporal dev server with no custom search attribute; tests using it are marked network."""
    async with await WorkflowEnvironment.start_local(
        dev_server_existing_path=shutil.which("temporal")
    ) as env:
        target = env.client.service_client.config.target_host
        monkeypatch.setenv("TEMPORAL_ADDRESS", target)
        monkeypatch.setenv("TEMPORAL_NAMESPACE", env.client.namespace)
        monkeypatch.delenv("KP_ADMISSION_DATABASE_URL", raising=False)
        yield env.client


async def custom(client) -> dict[str, int]:
    listed = await client.operator_service.list_search_attributes(
        ListSearchAttributesRequest(namespace=client.namespace)
    )
    return dict(listed.custom_attributes)


@pytest.mark.network
async def test_register_search_attributes_adds_the_missing_ones_then_changes_nothing(
    bare_temporal, capsys
):
    names = sorted(key.name for key in SEARCH_ATTRIBUTES.values())
    keyword = IndexedValueType.INDEXED_VALUE_TYPE_KEYWORD
    await bare_temporal.operator_service.add_search_attributes(
        AddSearchAttributesRequest(
            namespace=bare_temporal.namespace, search_attributes={names[0]: keyword}
        )
    )
    assert await main_async(["register-search-attributes"]) == 0
    assert json.loads(capsys.readouterr().out) == {"registered": names[1:], "present": names[:1]}
    assert {n: (await custom(bare_temporal)).get(n) for n in names} == dict.fromkeys(names, keyword)

    assert await main_async(["register-search-attributes"]) == 0
    assert json.loads(capsys.readouterr().out) == {"registered": [], "present": names}


@pytest.mark.network
async def test_register_search_attributes_refuses_a_name_registered_with_another_type(
    bare_temporal, capsys
):
    name = SEARCH_ATTRIBUTES["trace_id"].name
    text = IndexedValueType.INDEXED_VALUE_TYPE_TEXT
    await bare_temporal.operator_service.add_search_attributes(
        AddSearchAttributesRequest(
            namespace=bare_temporal.namespace, search_attributes={name: text}
        )
    )
    assert await main_async(["register-search-attributes"]) == 1
    assert f"{name} is registered as" in capsys.readouterr().err
    assert (await custom(bare_temporal))[name] == text


async def main_async(argv: list[str]) -> int:
    """main() runs its own event loop; a pytest-asyncio test already has one."""
    return await asyncio.to_thread(main, argv)
