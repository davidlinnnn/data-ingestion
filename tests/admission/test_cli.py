"""The kp-admission roles as processes, on Testcontainers PostgreSQL and Temporal (#95)."""

import asyncio
import base64
import contextlib
import hashlib
import http.client
import json
import logging
import os
import re
import signal
import socket
import subprocess
import sys
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from prometheus_client import REGISTRY

from kp_admission import adoption, gauges, handoff, knowledge_profile
from kp_admission.cli import KEEP_ALIVE_S, JsonFormatter, main
from tests.admission.support import request, resource, revision, runs

CHECK = {
    "subject": {"type": "user", "id": "alice"},
    "action": "read",
    "resource": {"type": "resource", "id": "res_01"},
}


def role(command: str, env: dict[str, str], *options: str, **kwargs) -> subprocess.Popen:
    return subprocess.Popen(
        [sys.executable, "-m", "kp_admission.cli", command, *options],
        env=env,
        cwd=Path(__file__).parents[2],
        **kwargs,
    )


def free_port() -> int:
    with socket.socket() as probe:  # fixed ports collide across parallel runs
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


S3 = {  # the api reaches storage only when a batch is finalized
    "KP_S3_ENDPOINT": "http://127.0.0.1:9",
    "KP_S3_BUCKET": "kp-custody",
    "AWS_ACCESS_KEY_ID": "x",
    "AWS_SECRET_ACCESS_KEY": "x",
    "KP_ADMISSION_PUBLIC_URL": "https://kp.example",
}


PEP = hashlib.sha256(b"pep-1").hexdigest()  # api_env's PEP, wiki


def api_env(dsn: str, port: int) -> dict[str, str]:
    """A pilot api on `port` with one registered PEP, wiki, whose credential is pep-1; the Source
    km, whose credential is km-1; and the client research-agent, whose credential is agent-1."""
    return os.environ | {
        "KP_ADMISSION_DATABASE_URL": dsn,
        "KP_ADMISSION_API_PORT": str(port),
        "KP_AUTHZ_PROVIDER": "allow-all",
        "KP_DEPLOYMENT": "pilot",
        **S3,
        "KP_HANDOFF_DECLARATIONS": "{}",
        "KP_AUTHZ_PEP_CREDENTIALS": json.dumps({PEP: "wiki"}),
        "KP_CREDENTIALS": json.dumps(
            {
                hashlib.sha256(b"km-1").hexdigest(): {
                    "credential_id": "km-1",
                    "tenant_id": "t1",
                    "source_id": "km",
                    "scopes": ["submit", "manage_relations"],
                },
                hashlib.sha256(b"agent-1").hexdigest(): {
                    "credential_id": "agent-1",
                    "client_id": "research-agent",
                    "delegate": True,
                },
            }
        ),
    }


@pytest.mark.docker
async def test_two_dispatcher_processes_start_each_request_once_and_stop_on_sigterm(
    conn, dsn, temporal, temporal_address
):
    env = os.environ | {"KP_ADMISSION_DATABASE_URL": dsn, "TEMPORAL_ADDRESS": temporal_address}
    names = [f"dispatcher-{uuid.uuid4().hex[:8]}" for _ in range(2)]
    dispatchers = [role("dispatcher", env | {"PGAPPNAME": name}) for name in names]
    try:
        # Ready: its database session is open, which it opens after installing its SIGTERM
        # handler; a SIGTERM before then ends it by the signal.
        for _ in range(300):
            cursor = await conn.execute(
                "SELECT count(DISTINCT application_name) FROM pg_stat_activity"
                " WHERE application_name = ANY(%s)",
                (names,),
            )
            if await cursor.fetchone() == (2,):
                break
            await asyncio.sleep(0.1)
        else:
            pytest.fail("the dispatchers never opened their database sessions")
        request_ids = [(await request(conn, *await revision(conn)))[0] for _ in range(6)]
        for _ in range(100):
            cursor = await conn.execute("SELECT count(*) FROM outbox WHERE dispatched_at IS NULL")
            if await cursor.fetchone() == (0,):
                break
            await asyncio.sleep(0.1)
    finally:
        for dispatcher in dispatchers:
            dispatcher.send_signal(signal.SIGTERM)
    assert [dispatcher.wait(timeout=10) for dispatcher in dispatchers] == [0, 0]

    assert [await runs(temporal, request_id) for request_id in request_ids] == [1] * 6
    described = await temporal.get_workflow_handle(request_ids[0]).describe()
    assert described.task_queue == "paper-pdf-1.orchestration"
    reconciler = role("reconcile", env, stdout=subprocess.PIPE, text=True)
    out, _ = reconciler.communicate(timeout=30)
    assert (reconciler.returncode, json.loads(out)) == (0, {"running": 6})


@pytest.mark.docker
async def test_the_dispatcher_starts_while_temporal_is_down_and_its_rows_wait(conn, dsn):
    await request(conn, *await revision(conn))
    env = os.environ | {"KP_ADMISSION_DATABASE_URL": dsn, "TEMPORAL_ADDRESS": "127.0.0.1:9"}
    dispatcher = role("dispatcher", env, stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            cursor = await conn.execute("SELECT attempts, dispatched_at FROM outbox")
            if (await cursor.fetchone())[0]:
                break
            await asyncio.sleep(0.1)
    finally:
        dispatcher.send_signal(signal.SIGTERM)

    assert dispatcher.wait(timeout=30) == 0
    cursor = await conn.execute("SELECT attempts >= 1, dispatched_at FROM outbox")
    assert await cursor.fetchone() == (True, None)


def test_a_role_without_a_database_url_exits_2(monkeypatch, capsys):
    monkeypatch.delenv("KP_ADMISSION_DATABASE_URL", raising=False)

    assert main(["dispatcher"]) == 2
    assert "KP_ADMISSION_DATABASE_URL" in capsys.readouterr().err


@pytest.mark.parametrize("deployment", [None, "production", "Pilot"])
def test_the_api_refuses_the_allow_all_provider_outside_a_pilot(monkeypatch, capsys, deployment):
    monkeypatch.setenv("KP_ADMISSION_DATABASE_URL", "host=127.0.0.1 port=9")
    monkeypatch.setenv("KP_AUTHZ_PROVIDER", "allow-all")
    if deployment:
        monkeypatch.setenv("KP_DEPLOYMENT", deployment)
    else:
        monkeypatch.delenv("KP_DEPLOYMENT", raising=False)

    assert main(["api"]) == 2
    assert "KP_DEPLOYMENT=pilot" in capsys.readouterr().err


@pytest.mark.parametrize("command", ["reconcile", "expire"])
def test_only_the_api_and_the_dispatcher_take_a_metrics_port(monkeypatch, command):
    monkeypatch.setenv("KP_ADMISSION_DATABASE_URL", "host=127.0.0.1 port=9")

    with pytest.raises(SystemExit) as refused:
        main([command, "--metrics-port", "9100"])
    assert refused.value.code == 2


@pytest.mark.docker
@pytest.mark.network
async def test_the_api_in_a_pilot_serves_decisions_to_registered_peps_and_stops_on_sigterm(
    conn, dsn
):
    await resource(conn)
    port = free_port()
    api = role("api", api_env(dsn, port), stderr=subprocess.PIPE, text=True)
    try:
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}") as http:
            for _ in range(100):
                with contextlib.suppress(httpx.ConnectError):
                    registered = await http.post(
                        "/authz/v1/check", json=CHECK, headers={"authorization": "Bearer pep-1"}
                    )
                    break
                await asyncio.sleep(0.1)
            unregistered = await http.post(
                "/authz/v1/check", json=CHECK, headers={"authorization": "Bearer pep-2"}
            )
    finally:
        api.send_signal(signal.SIGTERM)

    _, log = api.communicate(timeout=10)
    assert api.returncode == -signal.SIGTERM
    assert "Finished server process" in log  # a graceful stop, not the signal's default action
    assert (registered.status_code, registered.json()["outcome"]) == (200, "allow")
    assert unregistered.status_code == 401


SOURCE = {"credential_id": "c1", "tenant_id": "t1", "source_id": "km", "scopes": ["submit"]}
PIPELINE = {
    "pipeline_id": "kp-canonicalization",
    "track": "canonical",
    "stages": ["prepare", "parse", "enrich", "finalize"],
    "start_deadline_s": 1800,
    "update_interval_s": 1800,
}
WIKI = {  # a projection's registration (§7.4)
    "pipeline_id": "kp-wiki",
    "track": "wiki",
    "wait_s": 1800,
    "removal_wait_s": 120,
    "write_window_s": 60,
}
# The keys of KP_CREDENTIALS, KP_PIPELINES and KP_AUTHZ_PEP_CREDENTIALS: credential digests (#587).
D0, D1, D2, D3 = (hashlib.sha256(f"credential-{n}".encode()).hexdigest() for n in range(4))
CREDENTIAL = base64.b64encode(bytes(range(32))).decode()  # a credential as the deployment makes one
NOT_A_DIGEST = "not a SHA-256 hex digest: 64 lowercase hexadecimal characters; the key is not shown"
AT_A_KEY = f"at a key ({NOT_A_DIGEST})"
EMPTY = hashlib.sha256(b"").hexdigest()  # what sha256sum prints for an empty TOKEN
EMPTY_CREDENTIAL = "the SHA-256 of an empty credential: make the credential, then its digest"
NOT_A_SOURCE_ID = "not a Source id: ASCII letters, digits, - and _"
NOT_A_RESOURCE_KEY = "not a Resource key: 1 to 200 ASCII letters, digits, - and _"


MALFORMED = [
    ("KP_AUTHZ_PEP_CREDENTIALS", "not json"),
    ("KP_AUTHZ_PEP_CREDENTIALS", "[]"),
    ("KP_AUTHZ_PEP_CREDENTIALS", json.dumps({D0: 1})),
    ("KP_CREDENTIALS", "not json"),
    ("KP_CREDENTIALS", json.dumps({D0: {"credential_id": "c1", "source_id": "km"}})),
    (
        "KP_CREDENTIALS",
        json.dumps(
            {D0: {"credential_id": "c1", "tenant_id": "t1", "source_id": "km", "scopes": []}}
        ),
    ),
    ("KP_CREDENTIALS", json.dumps({D1: SOURCE, D2: SOURCE})),
    (
        "KP_CREDENTIALS",
        json.dumps({D1: SOURCE, D2: SOURCE | {"credential_id": "c2", "tenant_id": "t2"}}),
    ),
    ("KP_PIPELINES", "not json"),
    (
        "KP_PIPELINES",
        json.dumps({D1: {"pipeline_id": "kp-canonicalization", "track": "canonical"}}),
    ),
    # Canonical processing's stages and deadlines (§7.3), each required of it.
    ("KP_PIPELINES", json.dumps({D1: PIPELINE | {"stages": None}})),
    ("KP_PIPELINES", json.dumps({D1: PIPELINE | {"start_deadline_s": None}})),
    ("KP_PIPELINES", json.dumps({D1: PIPELINE | {"update_interval_s": None}})),
    # Two credentials of one pipeline rotate; they must not disagree on its registration.
    ("KP_PIPELINES", json.dumps({D1: PIPELINE, D2: PIPELINE | {"stages": ["prepare"]}})),
    ("KP_PIPELINES", json.dumps({D1: PIPELINE, D2: PIPELINE | {"pipeline_id": "other"}})),
    # A projection's reports are keyed by its track, so one pipeline has it (spec §7.4).
    (
        "KP_PIPELINES",
        json.dumps(
            {
                D1: PIPELINE | {"track": "wiki"},
                D2: PIPELINE | {"pipeline_id": "w2", "track": "wiki"},
            }
        ),
    ),
    # A projection without its handoff values, or with a write window above 300 s.
    ("KP_PIPELINES", json.dumps({D1: PIPELINE | {"track": "wiki"}})),
    (
        "KP_PIPELINES",
        json.dumps({D1: PIPELINE | WIKI | {"wait_s": None}}),
    ),
    ("KP_PIPELINES", json.dumps({D1: PIPELINE | WIKI | {"write_window_s": 301}})),
    # max_failed_reports, when given: an integer from 1 to 50 (§7.4, #479).
    ("KP_PIPELINES", json.dumps({D1: PIPELINE | WIKI | {"max_failed_reports": 0}})),
    ("KP_PIPELINES", json.dumps({D1: PIPELINE | WIKI | {"max_failed_reports": 51}})),
    ("KP_PIPELINES", json.dumps({D1: PIPELINE | WIKI | {"max_failed_reports": 8.5}})),
    # Strictly an integer: a boolean, a string or a float of one is refused, not coerced.
    ("KP_PIPELINES", json.dumps({D1: PIPELINE | WIKI | {"max_failed_reports": True}})),
    ("KP_PIPELINES", json.dumps({D1: PIPELINE | WIKI | {"max_failed_reports": "8"}})),
    ("KP_PIPELINES", json.dumps({D1: PIPELINE | WIKI | {"max_failed_reports": 8.0}})),
    # A key that is not a digest (#587): upper case, sha256sum's whole line, the credential itself.
    ("KP_AUTHZ_PEP_CREDENTIALS", json.dumps({D0.upper(): "wiki"})),
    ("KP_CREDENTIALS", json.dumps({f"{D1}  -": SOURCE})),
    ("KP_PIPELINES", json.dumps({CREDENTIAL: PIPELINE})),
    ("KP_CREDENTIALS", json.dumps({EMPTY: SOURCE})),  # a credential never made
    ("KP_ADMISSION_API_PORT", "http"),
    ("KP_SOURCES", '{"km": {"ordering": "newest"}}'),
    # A Source id and a default key outside the rule (#635, ruled 2026-12-16).
    ("KP_CREDENTIALS", json.dumps({D1: SOURCE | {"source_id": "k/m"}})),
    ("KP_SOURCES", '{"k/m": {}}'),
    ("KP_SOURCES", '{"": {}}'),
    ("KP_SOURCES", '{"km": {"default_resource_id": "hr/all"}}'),
    ("KP_SOURCES", json.dumps({"km": {"default_resource_id": "a" * 201}})),
    ("KP_MAX_FILE_SIZE", "50MB"),
    ("KP_PAUSE_BACKLOG", "-1"),
    ("KP_S3_BUCKET", ""),
    ("KP_ADMISSION_PUBLIC_URL", ""),
    ("KP_ADMISSION_PUBLIC_URL", "http://kp.example"),
    ("KP_ADMISSION_PUBLIC_URL", "https://kp.example/v1"),
    ("KP_HANDOFF_DECLARATIONS", "not json"),
    ("KP_HANDOFF_DECLARATIONS", '{"restore": -1}'),
    ("KP_HANDOFF_DECLARATIONS", '{"retire": {"wiki": 0}}'),
    ("KP_HANDOFF_DECLARATIONS", '{"rewind": 1}'),
]
# check-config's settings (#517): the api's JSON ones that need no database, store or Secret.
CHECKED = (
    "KP_AUTHZ_PEP_CREDENTIALS",
    "KP_CREDENTIALS",
    "KP_PIPELINES",
    "KP_SOURCES",
    "KP_HANDOFF_DECLARATIONS",
)


@pytest.mark.parametrize("variable, value", MALFORMED)
def test_the_api_refuses_a_malformed_setting(monkeypatch, capsys, variable, value):
    pilot_api(monkeypatch)
    monkeypatch.setenv(variable, value)

    assert main(["api"]) == 2
    assert variable in capsys.readouterr().err


def pilot_api(monkeypatch) -> None:
    """A pilot api's settings, without a reachable database."""
    monkeypatch.setenv("KP_ADMISSION_DATABASE_URL", "host=127.0.0.1 port=9")
    monkeypatch.setenv("KP_AUTHZ_PROVIDER", "allow-all")
    monkeypatch.setenv("KP_DEPLOYMENT", "pilot")
    for name, setting in S3.items():
        monkeypatch.setenv(name, setting)


def without(registration: dict, field: str) -> dict:
    return {k: v for k, v in registration.items() if k != field}


@pytest.mark.parametrize(
    "variable, value, line",
    [
        # The cases of #517: a field misspelt, left out, out of bounds, of the wrong type; one
        # track twice; a JSON syntax error. The location is the entry's key, its digest.
        (
            "KP_PIPELINES",
            json.dumps({D1: without(WIKI, "removal_wait_s") | {"removal_wait": 120}}),
            f"at {D1}.removal_wait (Extra inputs are not permitted)",
        ),
        (
            "KP_PIPELINES",
            json.dumps({D1: without(WIKI, "write_window_s")}),
            f"at {D1} (Value error, write_window_s required for a projection)",
        ),
        (
            "KP_PIPELINES",
            json.dumps({D1: WIKI | {"write_window_s": 301}}),
            f"at {D1}.write_window_s (Input should be less than or equal to 300)",
        ),
        (
            "KP_PIPELINES",
            json.dumps({D1: WIKI | {"wait_s": "half an hour"}}),
            f"at {D1}.wait_s"
            " (Input should be a valid integer, unable to parse string as an integer)",
        ),
        (
            "KP_PIPELINES",
            json.dumps({D1: WIKI, D2: WIKI | {"pipeline_id": "kp-wiki-2"}}),
            f"at {D2}.track (another pipeline registers this track)",
        ),
        (
            "KP_PIPELINES",
            '{"d1": ',
            "at (root) (Invalid JSON: EOF while parsing a value at line 1 column 7)",
        ),
        # Two credentials of one pipeline that disagree; canonical processing's missing values.
        (
            "KP_PIPELINES",
            json.dumps({D1: WIKI, D2: WIKI | {"wait_s": 60}}),
            f"at {D2} (another credential of its pipeline_id registers it differently)",
        ),
        (
            "KP_PIPELINES",
            json.dumps({D1: without(without(PIPELINE, "stages"), "update_interval_s")}),
            f"at {D1} (Value error, stages, update_interval_s required for canonical processing)",
        ),
        # Every error is named, not the first only.
        (
            "KP_PIPELINES",
            json.dumps({D1: WIKI | {"write_window_s": 0}, D2: WIKI | {"wait_s": 1.5}}),
            f"at {D1}.write_window_s (Input should be greater than 0),"
            f" {D2}.wait_s (Input should be a valid integer, got a number with a fractional part)",
        ),
        # The other JSON settings name a location in the same form, their checks across entries
        # included (#517).
        (
            "KP_CREDENTIALS",
            "not json",
            "at (root) (Invalid JSON: expected ident at line 1 column 2)",
        ),
        (
            "KP_CREDENTIALS",
            json.dumps({D1: SOURCE, D2: SOURCE, D3: SOURCE | {"tenant_id": "t2"}}),
            f"at {D2}.credential_id (another credential has this credential_id),"
            f" {D3}.credential_id (another credential has this credential_id),"
            f" {D3}.tenant_id (another Source credential names another tenant_id)",
        ),
        (
            "KP_CREDENTIALS",
            json.dumps({D1: SOURCE, D2: SOURCE | {"credential_id": "c2", "tenant_id": "t2"}}),
            f"at {D2}.tenant_id (another Source credential names another tenant_id)",
        ),
        (
            "KP_HANDOFF_DECLARATIONS",
            '{"retire": {"wiki": "1"}}',
            "at retire.wiki (Input should be a valid integer)",
        ),
        (
            "KP_SOURCES",
            '{"km": {"ordering": "newest"}}',
            "at km.ordering (Input should be 'source_version' or 'arrival')",
        ),
        # The rule of Source ids and keys (#635): one line per fault, every one named.
        (
            "KP_CREDENTIALS",
            json.dumps({D1: SOURCE | {"source_id": "k.m"}, D2: SOURCE | {"credential_id": "c2"}}),
            f"at {D1}.source_id ({NOT_A_SOURCE_ID})",
        ),
        (
            "KP_SOURCES",
            json.dumps({"k/m": {}, "km": {"default_resource_id": "hr all"}, "hr": {}}),
            f"at k/m ({NOT_A_SOURCE_ID}), km.default_resource_id ({NOT_A_RESOURCE_KEY})",
        ),
        ("KP_SOURCES", '{"": {}}', f'at "" ({NOT_A_SOURCE_ID})'),  # an empty key, shown
        (
            "KP_AUTHZ_PEP_CREDENTIALS",
            json.dumps({D1: 1}),
            f"at {D1} (Input should be a valid string)",
        ),
        ("KP_AUTHZ_PEP_CREDENTIALS", "[]", "at (root) (Input should be a valid dictionary)"),
        (
            "KP_AUTHZ_PEP_CREDENTIALS",
            "not json",
            "at (root) (Invalid JSON: Expecting value at line 1 column 1)",
        ),
        # A key that is not a digest is named by a field of its entry, never shown: it may be the
        # credential itself (#587). The setting's other errors wait, so no key is shown at all.
        # A PEP's entry is a string, the credential itself when key and value are swapped: unnamed.
        ("KP_AUTHZ_PEP_CREDENTIALS", json.dumps({D0: "rag", D0.upper(): "wiki"}), AT_A_KEY),
        ("KP_AUTHZ_PEP_CREDENTIALS", json.dumps({"retrieval": CREDENTIAL}), AT_A_KEY),
        (
            "KP_CREDENTIALS",
            json.dumps({f"{D1}  -": SOURCE, D2: SOURCE}),
            f"at the key of credential_id c1 ({NOT_A_DIGEST})",
        ),
        (
            "KP_PIPELINES",
            json.dumps({CREDENTIAL: WIKI, D2: WIKI | {"write_window_s": 301}}),
            f"at the key of track wiki ({NOT_A_DIGEST})",
        ),
        # An entry with no field to name it by.
        ("KP_PIPELINES", json.dumps({"d1": [1]}), AT_A_KEY),
        # The digest of an empty credential: TOKEN was empty when its digest was made.
        (
            "KP_PIPELINES",
            json.dumps({EMPTY: WIKI}),
            f"at the key of track wiki ({EMPTY_CREDENTIAL})",
        ),
    ],
)
def test_an_invalid_setting_is_named_by_entry_and_field_with_the_reason(
    monkeypatch, capsys, variable, value, line
):
    pilot_api(monkeypatch)
    monkeypatch.setenv("KP_HANDOFF_DECLARATIONS", "{}")
    monkeypatch.setenv(variable, value)

    assert main(["api"]) == 2
    assert capsys.readouterr().err == f"{variable} is not valid {line}\n"


VALID = {
    "KP_AUTHZ_PEP_CREDENTIALS": json.dumps({D3: "wiki"}),
    "KP_CREDENTIALS": json.dumps({D1: SOURCE}),
    "KP_PIPELINES": json.dumps({D2: PIPELINE, D3: WIKI}),
    "KP_SOURCES": json.dumps({"km": {"ordering": "arrival"}}),
    "KP_HANDOFF_DECLARATIONS": "{}",
}


def checking(monkeypatch, settings: dict[str, str]) -> None:
    """Only `settings`: no database URL, no storage settings, no authz provider."""
    for name in ("KP_ADMISSION_DATABASE_URL", "KP_AUTHZ_PROVIDER", "KP_DEPLOYMENT", *S3, *CHECKED):
        monkeypatch.delenv(name, raising=False)
    for name, setting in settings.items():
        monkeypatch.setenv(name, setting)


def test_check_config_passes_valid_settings_with_no_database_or_storage(monkeypatch, capsys):
    checking(monkeypatch, VALID)
    assert main(["check-config"]) == 0
    # Absent, the four the api reads as `{}` are valid; the declarations must be stated.
    checking(monkeypatch, {"KP_HANDOFF_DECLARATIONS": "{}"})
    assert main(["check-config"]) == 0
    assert capsys.readouterr() == ("", "")


def test_check_config_connects_to_no_database_it_is_given(monkeypatch, capsys):
    checking(monkeypatch, VALID | {"KP_ADMISSION_DATABASE_URL": "host=127.0.0.1 port=9"})

    assert main(["check-config"]) == 0
    assert capsys.readouterr() == ("", "")


@pytest.mark.parametrize(
    "value", [f'{{"{D3}": 1, "{D3}": "wiki"}}', f'{{"{D3}": "\\ud800"}}', f'{{"{D3}": ""}}']
)
def test_the_pep_credentials_accept_what_they_did_before_517(monkeypatch, value):
    """A JSON object of strings as Python's json reads it: a duplicate key's last value."""
    checking(monkeypatch, VALID | {"KP_AUTHZ_PEP_CREDENTIALS": value})

    assert main(["check-config"]) == 0


@pytest.mark.parametrize("variable, value", [c for c in MALFORMED if c[0] in CHECKED])
def test_check_config_refuses_a_malformed_setting_with_the_apis_line(
    monkeypatch, capsys, variable, value
):
    pilot_api(monkeypatch)
    for name, setting in VALID.items():
        monkeypatch.setenv(name, setting)
    monkeypatch.setenv(variable, value)
    assert main(["api"]) == 2
    refused = capsys.readouterr().err

    checking(monkeypatch, VALID | {variable: value})
    assert (main(["check-config"]), capsys.readouterr().err) == (2, refused)


def test_check_config_names_every_setting_that_fails(monkeypatch, capsys):
    settings = VALID | {"KP_PIPELINES": "not json", "KP_SOURCES": '{"km": {"ordering": "newest"}}'}
    checking(monkeypatch, without(settings, "KP_HANDOFF_DECLARATIONS"))

    assert main(["check-config"]) == 2
    assert capsys.readouterr().err == (
        "KP_PIPELINES is not valid at (root) (Invalid JSON: expected ident at line 1 column 2)\n"
        "KP_SOURCES is not valid at km.ordering (Input should be 'source_version' or 'arrival')\n"
        "KP_HANDOFF_DECLARATIONS is required: `{}` when nothing is declared\n"
    )


def test_a_projection_is_refused_unless_its_credential_also_reads(monkeypatch, capsys):
    """§7.4: a projection's credential is registered in KP_PIPELINES and in
    KP_AUTHZ_PEP_CREDENTIALS, which opens /read/v1/ to it (#587). Canonical processing's needs only
    the first; a PEP that registers no pipeline is a query side and needs only the second."""
    settings = VALID | {
        "KP_PIPELINES": json.dumps({D1: PIPELINE, D2: WIKI, D3: WIKI}),
        "KP_AUTHZ_PEP_CREDENTIALS": json.dumps({D2: "wiki", D0: "query"}),
    }
    line = (
        f"KP_PIPELINES is not valid at {D3}.track"
        " (a projection's credential that KP_AUTHZ_PEP_CREDENTIALS does not register)\n"
    )
    pilot_api(monkeypatch)
    for name, setting in settings.items():
        monkeypatch.setenv(name, setting)
    assert (main(["api"]), capsys.readouterr().err) == (2, line)

    checking(monkeypatch, settings)
    assert (main(["check-config"]), capsys.readouterr().err) == (2, line)


def test_one_registration_under_two_credentials_is_valid(monkeypatch, capsys):
    """Two digests carry one registration while a credential is rotated (§7.3): the api goes on to
    its next check, here a port that is not a number."""
    pilot_api(monkeypatch)
    monkeypatch.setenv("KP_PIPELINES", json.dumps({D1: WIKI, D2: WIKI, D3: PIPELINE}))
    monkeypatch.setenv("KP_AUTHZ_PEP_CREDENTIALS", json.dumps({D1: "wiki", D2: "wiki"}))
    monkeypatch.setenv("KP_ADMISSION_API_PORT", "x")

    assert main(["api"]) == 2
    assert capsys.readouterr().err == "KP_ADMISSION_API_PORT must be a port number\n"


@pytest.mark.network
async def test_the_api_starts_with_a_projection_registered_by_its_handoff_values_only():
    """A projection registers its id, track and the three values of §7.4, and may add
    max_failed_reports; the stages and deadlines of §7.3 are canonical processing's."""
    port = free_port()
    rag = WIKI | {"pipeline_id": "kp-rag", "track": "rag", "max_failed_reports": 50}
    pipelines = {D1: PIPELINE, D2: WIKI, D3: rag}
    reads = {D2: "wiki", D3: "rag"}  # a projection reads with the credential it reports with
    env = api_env("host=127.0.0.1 port=9", port) | {
        "KP_PIPELINES": json.dumps(pipelines),
        "KP_AUTHZ_PEP_CREDENTIALS": json.dumps(reads),
    }
    api = role("api", env)
    try:
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}") as http:
            for _ in range(100):
                with contextlib.suppress(httpx.ConnectError):
                    health = await http.get("/healthz")
                    break
                await asyncio.sleep(0.1)
    finally:
        api.send_signal(signal.SIGTERM)
        api.wait(timeout=10)

    assert health.status_code == 200


@pytest.mark.network
async def test_the_api_without_a_database_stays_healthy_and_its_503s_reach_metrics_and_logs():
    port, metrics_port = free_port(), free_port()
    trace = "4bf92f3577b34da6a3ce929d0e0e4736"
    api = role(
        "api",
        api_env("host=127.0.0.1 port=9", port),
        "--metrics-port",
        str(metrics_port),
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}") as http:
            for _ in range(100):
                with contextlib.suppress(httpx.ConnectError):
                    health = await http.get("/healthz")
                    break
                await asyncio.sleep(0.1)
            checked = await http.post(
                "/authz/v1/check",
                json=CHECK,
                headers={
                    "authorization": "Bearer pep-1",
                    "traceparent": f"00-{trace}-00f067aa0ba902b7-01",
                },
            )
            metrics = (await http.get(f"http://127.0.0.1:{metrics_port}/metrics")).text
    finally:
        api.send_signal(signal.SIGTERM)

    _, log = api.communicate(timeout=10)
    assert health.status_code == 200
    assert (checked.status_code, checked.headers["x-trace-id"]) == (503, trace)
    counted = 'kp_authz_decisions_total{operation="check",outcome="unavailable",pep="wiki"} 1.0'
    assert counted in metrics.splitlines()
    lines = [json.loads(line) for line in log.splitlines()]
    [no_decision] = [line for line in lines if line["message"] == "no decision"]
    assert (no_decision["trace_id"], no_decision["pep"]) == (trace, "wiki")
    [access] = [line for line in lines if "/authz/v1/check" in line["message"]]
    assert (access["logger"], access["trace_id"]) == ("uvicorn.access", trace)


@pytest.mark.network
def test_the_api_answers_on_a_connection_left_idle_past_uvicorns_default_keep_alive():
    idle = 6.5  # past uvicorn's default 5 s (#579)
    assert idle < KEEP_ALIVE_S
    port = free_port()
    api = role("api", api_env("host=127.0.0.1 port=9", port), stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            with contextlib.suppress(ConnectionRefusedError):
                connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                connection.request("GET", "/healthz")
                break
            time.sleep(0.1)
        connection.getresponse().read()
        time.sleep(idle)
        try:  # the same connection, as a proxy or a client pool reuses it
            connection.request("GET", "/healthz")
            again: int | str = connection.getresponse().status
        except (http.client.HTTPException, OSError) as error:
            again = repr(error)
    finally:
        api.send_signal(signal.SIGTERM)
        api.wait(timeout=10)

    assert again == 200


@pytest.mark.docker
@pytest.mark.network
async def test_the_api_serves_registered_sources_and_clients_and_logs_and_counts_each_call(dsn):
    port, metrics_port = free_port(), free_port()
    api = role(
        "api",
        api_env(dsn, port),
        "--metrics-port",
        str(metrics_port),
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}") as http:
            for _ in range(100):
                with contextlib.suppress(httpx.ConnectError):
                    await http.get("/healthz")
                    break
                await asyncio.sleep(0.1)
            registered = await http.put(
                "/v1/resources/hr-all", headers={"authorization": "Bearer km-1"}
            )
            by_client = await http.get("/v1/resources", headers={"authorization": "Bearer agent-1"})
            unknown = await http.get("/v1/resources", headers={"authorization": "Bearer pep-1"})
            metrics = (await http.get(f"http://127.0.0.1:{metrics_port}/metrics")).text
    finally:
        api.send_signal(signal.SIGTERM)

    _, log = api.communicate(timeout=10)
    assert (registered.status_code, registered.json()["key"]) == (201, "hr-all")
    assert (by_client.status_code, unknown.status_code) == (403, 401)
    counted = 'kp_api_calls_total{operation="register_resource",status="201"} 1.0'
    assert counted in metrics.splitlines()
    lines = [json.loads(line) for line in log.splitlines()]
    [put] = [line for line in lines if '"PUT /v1/resources/' in line["message"]]
    assert (put["source_id"], put["credential_id"]) == ("km", "km-1")
    [client] = [
        line for line in lines if '"GET /v1/resources' in line["message"] and line.get("client_id")
    ]
    assert client["credential_id"] == "agent-1"


async def test_the_adoption_commands_and_the_expiry_run_print_their_outcome(dsn, conn):
    env = os.environ | {"KP_ADMISSION_DATABASE_URL": dsn, **S3}

    def run(*args: str) -> tuple[int, dict]:
        done = subprocess.run(
            [sys.executable, "-m", "kp_admission.cli", *args],
            env=env,
            capture_output=True,
            text=True,
        )
        return done.returncode, json.loads(done.stdout)

    assert run("adopt", "--tenant", "t1", "application/pdf", "paper-pdf@1") == (
        0,
        {"adopted_version": "paper-pdf@1", "adoption_sequence": 1},
    )
    assert run("adopt", "--tenant", "t1", "--refresh", "all", "application/pdf", "paper-pdf@1") == (
        0,
        {"adopted_version": "paper-pdf@1", "adoption_sequence": 2},
    )  # a new refresh scope is a new adoption
    cancel = ("cancel-adoption", "--tenant", "t1", "application/pdf")
    assert run(*cancel, "paper-pdf@2") == (1, {"cancelled": False})
    assert run(*cancel, "paper-pdf@1") == (0, {"cancelled": True})
    await conn.execute(
        "INSERT INTO batch (batch_id, tenant_id, source_id, state, expires_at)"
        " VALUES ('bat_1', 't1', 'km', 'open', now() - interval '1 minute')"
    )
    began = datetime.now(UTC).timestamp()
    assert run("expire") == (
        0,
        {"expired": 1, "cleaned": 0, "left": 0},
    )  # it expired under an hour ago
    await gauges.observe(conn)  # the api's measure of the expiry run
    outcomes = ("expired", "cleaned", "left")
    assert {
        o: REGISTRY.get_sample_value("kp_admission_expired_batches", {"outcome": o})
        for o in outcomes
    } == {"expired": 1, "cleaned": 0, "left": 0}
    last_run = REGISTRY.get_sample_value(
        "kp_admission_job_last_run_timestamp_seconds", {"job": "expire"}
    )
    assert began - 1 <= last_run <= datetime.now(UTC).timestamp() + 1  # type: ignore[operator]


@pytest.mark.docker
async def test_set_profile_is_a_one_shot_run_that_takes_only_registered_projections(conn, dsn):
    """It prints the profile_seq as JSON. A name KP_PIPELINES does not register as a projection
    is refused and nothing changes; the names a profile drops are not checked (#517)."""
    retrieval = WIKI | {"pipeline_id": "kp-retrieval", "track": "retrieval"}
    pipelines = {D1: PIPELINE, D2: WIKI, D3: retrieval}
    env = os.environ | {"KP_ADMISSION_DATABASE_URL": dsn, "KP_PIPELINES": json.dumps(pipelines)}

    def run(*projections: str) -> tuple[int, str, str]:
        done = subprocess.run(
            [sys.executable, "-m", "kp_admission.cli", "set-profile", "--tenant", "t1", "s1"]
            + list(projections),
            env=env,
            capture_output=True,
            text=True,
        )
        return done.returncode, done.stdout, done.stderr

    async def profile() -> list[tuple]:
        cursor = await conn.execute("SELECT projections, profile_seq FROM source")
        return await cursor.fetchall()

    code, out, _ = run("retrieval", "wiki")
    assert (code, await profile()) == (0, [(["retrieval", "wiki"], json.loads(out)["profile_seq"])])
    before = await profile()
    assert run("retrieval", "wikki", "canonical") == (
        2,
        "",
        "KP_PIPELINES registers no projection named wikki, canonical\n",
    )
    assert await profile() == before
    # The list gets shorter, then empty; a name set before set-profile checked them leaves as any.
    await knowledge_profile.set_profile(
        conn, tenant_id="t1", source_id="s1", projections=["retrieval", "wiki", "wikki"]
    )
    for fewer in (["wiki"], []):
        code, out, _ = run(*fewer)
        assert (code, await profile()) == (0, [(fewer, json.loads(out)["profile_seq"])])


@pytest.mark.parametrize(
    "value, line",
    [
        (None, "KP_PIPELINES is required: set-profile takes only the projections it registers"),
        ("[]", "KP_PIPELINES is not valid at (root) (Input should be an object)"),
    ],
)
def test_set_profile_refuses_to_run_without_a_valid_kp_pipelines(monkeypatch, capsys, value, line):
    """Before it connects, as the database here is unreachable; for an empty list too."""
    monkeypatch.setenv("KP_ADMISSION_DATABASE_URL", "host=127.0.0.1 port=9")
    if value is None:
        monkeypatch.delenv("KP_PIPELINES", raising=False)
    else:
        monkeypatch.setenv("KP_PIPELINES", value)

    assert main(["set-profile", "--tenant", "t1", "s1"]) == 2
    assert capsys.readouterr().err == f"{line}\n"


@pytest.mark.docker
@pytest.mark.network
async def test_the_api_exports_the_job_gauges_on_its_metrics_port(conn, dsn):
    await conn.execute(  # an enforce run's record (#98)
        "INSERT INTO job_gauge (name, label, value)"
        " VALUES ('kp_admission_deletions_unenforced', 'held', 2)"
    )
    await conn.execute(  # an apply-adoption run's record (#261)
        "INSERT INTO adoption_status (tenant_id, media_type, result, reason, since)"
        " VALUES ('t1', 'application/pdf', 'refused', 'version_withdrawn', now())"
    )
    await request(conn, *await revision(conn))  # awaiting dispatch, measured from the database
    port, metrics_port = free_port(), free_port()
    wiki = PIPELINE | WIKI
    env = api_env(dsn, port) | {"KP_PIPELINES": json.dumps({PEP: wiki})}  # wiki reports with it
    api = role("api", env, "--metrics-port", str(metrics_port))
    try:
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{metrics_port}") as http:
            for _ in range(100):
                with contextlib.suppress(httpx.ConnectError):
                    page = (await http.get("/metrics")).text
                    # The gauge the observe loop sets last: a scrape mid-loop lacks the rest.
                    if 'kp_admission_deletions_unenforced{reason="held"}' in page:
                        break
                await asyncio.sleep(0.1)
    finally:
        api.send_signal(signal.SIGTERM)
        api.wait(timeout=10)

    assert (
        'kp_admission_adoption_status{media_type="application/pdf",reason="version_withdrawn",'
        'result="refused"} 1.0'
    ) in page
    assert 'kp_admission_deletions_unenforced{reason="held"} 2.0' in page
    assert "kp_admission_requests_awaiting_dispatch 1.0" in page.splitlines()


@pytest.mark.docker
@pytest.mark.network
async def test_the_dispatcher_counts_its_outcomes_on_its_metrics_port(dsn):
    metrics_port = free_port()
    env = os.environ | {"KP_ADMISSION_DATABASE_URL": dsn, "TEMPORAL_ADDRESS": "127.0.0.1:9"}
    dispatcher = role("dispatcher", env, "--metrics-port", str(metrics_port))
    page = ""
    try:
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{metrics_port}") as http:
            for _ in range(100):
                with contextlib.suppress(httpx.ConnectError):
                    page = (await http.get("/metrics")).text
                    break
                await asyncio.sleep(0.1)
    finally:
        dispatcher.send_signal(signal.SIGTERM)
        dispatcher.wait(timeout=10)

    for outcome in ("dispatched", "start_failed", "document_deleted", "version_withdrawn"):
        assert f'kp_admission_dispatches_total{{outcome="{outcome}"}} 0.0' in page.splitlines()
    assert "kp_admission_requests_awaiting_dispatch" not in page  # the api's, from the database


@pytest.mark.docker
async def test_apply_adoption_logs_one_line_per_media_type_and_fails_on_a_refusal(
    dsn, conn, temporal_address
):
    """The CronJob of #261. Storage is unreachable: no test workflow is started here, so the
    gate stops at Temporal, where no version is deployed."""
    env = os.environ | {"KP_ADMISSION_DATABASE_URL": dsn, "TEMPORAL_ADDRESS": temporal_address}
    env |= S3

    def run(declared: object, **more: str) -> tuple[int, list[dict]]:
        done = subprocess.run(
            [sys.executable, "-m", "kp_admission.cli", "apply-adoption", "--tenant", "t1"],
            env=env | {"KP_ADOPTION": json.dumps(declared)} | more,
            capture_output=True,
            text=True,
        )
        lines = [json.loads(line) for line in done.stderr.splitlines()]
        return done.returncode, [line for line in lines if "result" in line]

    pdf = {"declaration": 1, "version": "paper-pdf@1", "refresh": "none"}
    waiting, waits = run({"application/pdf": pdf})
    down, downs = run({"application/pdf": pdf}, TEMPORAL_ADDRESS="127.0.0.1:9")
    cancel = {"declaration": 1, "version": "none", "refresh": "none"}
    applied, applies = run({"application/pdf": cancel})
    refused, refusals = run({"application/pdf": cancel | {"version": "paper-pdf@1"}})
    bad = subprocess.run(
        [sys.executable, "-m", "kp_admission.cli", "apply-adoption", "--tenant", "t1"],
        env=env | {"KP_ADOPTION": "[]"},
        capture_output=True,
    )

    fields = ("media_type", "declaration", "version", "result", "reason")
    assert (waiting, [tuple(w[f] for f in fields) for w in waits]) == (
        0,
        [("application/pdf", 1, "paper-pdf@1", "waiting", "not_deployed")],
    )
    assert (down, [(d["result"], d["reason"]) for d in downs]) == (
        1,
        [("waiting", "gate_unavailable")],
    )
    assert (applied, [a["result"] for a in applies]) == (0, ["applied"])
    assert (refused, [(r["result"], r["reason"]) for r in refusals]) == (
        1,
        [("refused", "declaration_not_raised")],
    )
    assert bad.returncode == 2


@pytest.mark.docker
async def test_enforce_and_scan_are_one_shot_runs_that_print_their_counts(conn, dsn):
    """#98: the deployment repo's CronJobs; enforce needs KP_HANDOFF_DECLARATIONS only (#414)."""
    uid, srv = await revision(conn)
    await conn.execute(
        "UPDATE document SET latest_source_revision_id = %s WHERE document_uid = %s", (srv, uid)
    )
    await adoption.adopt(conn, tenant_id="t1", media_type="application/pdf", version="paper-pdf@1")
    env = os.environ | {"KP_ADMISSION_DATABASE_URL": dsn}

    def run(command: str, **more: str) -> tuple[int, object]:
        process = role(command, env | more, stdout=subprocess.PIPE)
        printed = process.communicate(timeout=60)[0]
        return process.returncode, json.loads(printed) if printed else None

    assert run("scan") == (0, {"rerun": 1})
    assert run("scan") == (0, {})  # its request is active
    assert run("enforce", KP_HANDOFF_DECLARATIONS="{}") == (0, {})
    assert run("enforce", KP_HANDOFF_DECLARATIONS='{"restore": 1}') == (0, {"suspended_restore": 0})
    assert run("enforce") == (2, None)  # no declarations


@pytest.mark.parametrize("command", ["api", "enforce", "declare"])
def test_the_roles_of_the_handoff_refuse_to_start_without_its_declarations(
    monkeypatch, capsys, command
):
    monkeypatch.setenv("KP_ADMISSION_DATABASE_URL", "host=127.0.0.1 port=9")
    monkeypatch.setenv("KP_AUTHZ_PROVIDER", "allow-all")
    monkeypatch.setenv("KP_DEPLOYMENT", "pilot")
    monkeypatch.setenv("KP_PIPELINES", json.dumps({D1: PIPELINE | WIKI}))
    monkeypatch.setenv("KP_AUTHZ_PEP_CREDENTIALS", json.dumps({D1: "wiki"}))
    for name, setting in S3.items():
        monkeypatch.setenv(name, setting)
    monkeypatch.delenv("KP_HANDOFF_DECLARATIONS", raising=False)

    assert main([command]) == 2
    assert "KP_HANDOFF_DECLARATIONS is required" in capsys.readouterr().err


def test_an_invalid_declaration_is_named_where_it_fails(monkeypatch, capsys):
    monkeypatch.setenv("KP_ADMISSION_DATABASE_URL", "host=127.0.0.1 port=9")
    monkeypatch.setenv("KP_HANDOFF_DECLARATIONS", '{"retire": {"wiki": "1"}}')

    assert main(["declare"]) == 2
    assert "KP_HANDOFF_DECLARATIONS is not valid at retire.wiki" in capsys.readouterr().err


@pytest.mark.docker
async def test_declare_applies_each_declaration_once_and_fails_on_what_it_refuses(conn, dsn):
    """The CronJob of #412: one JSON line per declaration it applies or refuses; exit 1 when it
    refuses one."""
    env = os.environ | {"KP_ADMISSION_DATABASE_URL": dsn}

    def run(declared: str) -> tuple[int, list[dict]]:
        done = subprocess.run(
            [sys.executable, "-m", "kp_admission.cli", "declare"],
            env=env | {"KP_HANDOFF_DECLARATIONS": declared},
            capture_output=True,
            text=True,
        )
        return done.returncode, [json.loads(line) for line in done.stdout.splitlines()]

    assert run('{"restore": 1}') == (
        0,
        [{"kind": "restore", "number": 1, "applied": True, "records": 0}],
    )
    assert run('{"restore": 1}') == (0, [])
    stale = {"kind": "restore", "number": 0, "applied": False, "records": 0}
    assert run('{"restore": 0}') == (1, [stale | {"reason": "DECLARATION_STALE"}])
    wiki = {"projection": "wiki", "kind": "retire", "number": 1}
    unknown = wiki | {"applied": False, "records": 0, "reason": "PROJECTION_UNKNOWN"}
    assert run('{"restore": 1, "retire": {"wiki": 1}}') == (1, [unknown])
    await knowledge_profile.set_profile(conn, tenant_id="t1", source_id="s1", projections=["wiki"])
    named = wiki | {"applied": False, "records": 0, "reason": "PROFILE_NAMES_PROJECTION"}
    assert run('{"restore": 1, "retire": {"wiki": 1}}') == (1, [named])
    await handoff.projection_row(conn, "wiki", datetime.now(UTC))  # as its first call makes it
    await knowledge_profile.set_profile(conn, tenant_id="t1", source_id="s1", projections=[])
    started = datetime.now(UTC).timestamp()
    applied = wiki | {"applied": True, "records": 0}
    assert run('{"restore": 1, "retire": {"wiki": 1}}') == (0, [applied])
    assert run("[]")[0] == 2
    await gauges.observe(conn)
    last = REGISTRY.get_sample_value(
        "kp_admission_job_last_run_timestamp_seconds", {"job": "declare"}
    )
    assert last is not None and last >= started - 1


def test_a_logged_exception_keeps_its_types_and_frames_and_drops_every_message():
    secret, body = "s3cr3t", "Q3 revenue"

    def check():
        raise ValueError(f"credential: {secret}")

    try:
        try:
            check()
        except ValueError as cause:
            raise RuntimeError(f"body: {body}") from cause
    except RuntimeError:
        record = logging.LogRecord(
            "kp_admission.api", logging.WARNING, __file__, 1, "call failed", None, sys.exc_info()
        )
    record.correlation = {"trace_id": "4bf92f3577b34da6"}

    line = json.loads(JsonFormatter().format(record))

    assert re.fullmatch(
        r'RuntimeError\n  File ".*test_cli.py", line \d+, in test_a_logged_.*\n.*\n'
        r'caused by ValueError\n  File ".*test_cli.py", line \d+, in test_a_logged_.*\n.*\n'
        r'  File ".*test_cli.py", line \d+, in check\n.*\n',
        line["exception"],
    )
    assert line["trace_id"] == "4bf92f3577b34da6"
    assert "s3cr3t" not in json.dumps(line) and "revenue" not in json.dumps(line)
