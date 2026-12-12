"""The one-off actions of a deployment (#541), each run by a Job of the chart, never by hand in a
pod: apply the schema or a named migration, prepare the custody bucket, register the workflow's
search attributes in Temporal. Argo CD may run a Job again on any sync, so each action leaves
in place what is already right and a second run changes nothing."""

import re
from pathlib import Path
from typing import Any, LiteralString, cast

import psycopg
from botocore.exceptions import ClientError
from temporalio.api.enums.v1 import IndexedValueType
from temporalio.api.operatorservice.v1 import (
    AddSearchAttributesRequest,
    ListSearchAttributesRequest,
)
from temporalio.client import Client

from kp_admission import SCHEMA
from kp_admission.dispatcher import SEARCH_ATTRIBUTES

MIGRATIONS = {
    path.name: path for path in sorted((Path(__file__).parent / "migrations").glob("*.sql"))
}
TABLES = re.findall(r"^CREATE TABLE ([\w.]+)", SCHEMA, re.MULTILINE)  # authz.* among them

# Each worker writes a probe object under worker-probes/ at start (families/__init__.py).
LIFECYCLE_RULE = {
    "ID": "worker-probes",
    "Filter": {"Prefix": "worker-probes/"},
    "Status": "Enabled",
    "Expiration": {"Days": 1},
}


class SetupError(Exception):
    """A state the action does not repair; the message says what it found."""


def apply_schema(dsn: str) -> dict[str, str]:
    """schema.sql, whole, on a database holding none of its tables: `applied`. One holding all of
    them is left as it is: `present`; a database that has run since is changed by the migrations,
    not by this. One holding some of them raises SetupError naming the missing tables. The role
    must own the database: schema.sql sets two timeouts with ALTER DATABASE."""
    with psycopg.connect(dsn, autocommit=True) as conn:
        there = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM unnest(%s::text[]) AS name WHERE to_regclass(name) IS NOT NULL",
                (TABLES,),
            )
        }
        if len(there) == len(TABLES):
            return {"schema": "present"}
        if there:
            missing = ", ".join(t for t in TABLES if t not in there)
            raise SetupError(f"the database holds part of the schema; missing: {missing}")
        conn.execute(cast(LiteralString, SCHEMA))  # one string, one transaction
    return {"schema": "applied"}


def apply_migration(dsn: str, name: str) -> dict[str, str]:
    """One file of kp_admission/migrations, which can run again and changes nothing then. A lock
    timeout comes from the Job's PGOPTIONS (`-c lock_timeout=...`), as each file asks."""
    sql = MIGRATIONS[name].read_text()
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute(cast(LiteralString, sql))
    return {"migration": name}


def prepare_bucket(client: Any, bucket: str) -> dict[str, str]:
    """The custody bucket, created when absent, with LIFECYCLE_RULE among its lifecycle rules;
    other rules are kept. A bucket made beforehand whose versioning was ever on (object locking
    needs it) raises SetupError: a delete there keeps the content (deployment document § 3)."""
    try:
        client.head_bucket(Bucket=bucket)
        made = "present"
    except ClientError as error:
        if error.response["Error"]["Code"] not in ("404", "NoSuchBucket"):
            raise
        client.create_bucket(Bucket=bucket)
        made = "created"
    if status := client.get_bucket_versioning(Bucket=bucket).get("Status"):
        raise SetupError(f"bucket {bucket}: versioning is {status}; use a bucket that never had it")
    try:
        rules = client.get_bucket_lifecycle_configuration(Bucket=bucket)["Rules"]
    except ClientError as error:
        if error.response["Error"]["Code"] != "NoSuchLifecycleConfiguration":
            raise
        rules = []
    if LIFECYCLE_RULE in rules:
        return {"bucket": made, "lifecycle": "present"}
    kept = [rule for rule in rules if rule.get("ID") != LIFECYCLE_RULE["ID"]]
    client.put_bucket_lifecycle_configuration(
        Bucket=bucket, LifecycleConfiguration={"Rules": [*kept, LIFECYCLE_RULE]}
    )
    return {"bucket": made, "lifecycle": "set"}


async def register_search_attributes(client: Client) -> dict[str, list[str]]:
    """The dispatcher's search attributes as Keyword in the client's namespace, the ones missing
    added. A name registered with another type raises SetupError: Temporal cannot change a type,
    and every workflow start would then fail."""
    keyword = IndexedValueType.INDEXED_VALUE_TYPE_KEYWORD
    listed = await client.operator_service.list_search_attributes(
        ListSearchAttributesRequest(namespace=client.namespace)
    )
    there = dict(listed.custom_attributes)
    names = sorted(key.name for key in SEARCH_ATTRIBUTES.values())
    if wrong := [n for n in names if n in there and there[n] != keyword]:
        raise SetupError(
            "; ".join(
                f"{n} is registered as {IndexedValueType.Name(there[n])}, not Keyword"
                for n in wrong
            )
        )
    missing = [n for n in names if n not in there]
    if missing:
        await client.operator_service.add_search_attributes(
            AddSearchAttributesRequest(
                namespace=client.namespace, search_attributes=dict.fromkeys(missing, keyword)
            )
        )
    return {"registered": missing, "present": [n for n in names if n in there]}
