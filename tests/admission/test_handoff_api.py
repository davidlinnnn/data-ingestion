"""The handoff routes under /handoff/v1/ (#412, admission spec §7.4) with a real database: the
four calls as a projection's worker makes them, the calling identity, the shapes, and a token
the platform did not sign for the caller."""

import logging
from datetime import UTC, datetime

import httpx
import pytest
from prometheus_client import REGISTRY, generate_latest
from psycopg_pool import AsyncConnectionPool

from kp_admission import handoff_declare
from kp_admission.api import app
from tests.admission.authz_fake import FakeAuthorizer
from tests.admission.support import CANONICAL, INTAKE, PIPELINES, RETRIEVAL, newer
from tests.admission.test_handoff import accept, document, removals_owed
from tests.admission.test_status import digest

pytestmark = pytest.mark.docker

ERROR = {"domain": "wiki.example", "reason": "TOO_LONG", "message": "s3cr3t", "retryable": False}


@pytest.fixture
async def api(dsn):
    async with AsyncConnectionPool(dsn, kwargs={"autocommit": True}) as pool:

        def connect(token: str | None, restore: int = 0) -> httpx.AsyncClient:
            """A client of an api whose KP_HANDOFF_DECLARATIONS declares `restore`."""
            application = app(
                FakeAuthorizer(),
                {},
                {},
                pool,
                INTAKE,
                pipelines={digest(track): p for track, p in PIPELINES.items()},
                restore=restore,
            )
            headers = {"authorization": f"Bearer {token}"} if token else {}
            transport = httpx.ASGITransport(application)
            return httpx.AsyncClient(transport=transport, base_url="http://api", headers=headers)

        yield connect


async def offers(http: httpx.AsyncClient) -> list[dict]:
    response = await http.post("/handoff/v1/offers", json={"limit": 10})
    assert response.status_code == 200, response.text
    return response.json()["offers"]


COUNTERS = [
    ("kp_handoff_offers_total", {"projection": "retrieval", "kind": "update"}),
    ("kp_handoff_answers_total", {"projection": "retrieval", "answer": "write"}),
    ("kp_handoff_answers_total", {"projection": "retrieval", "answer": "done"}),
    ("kp_handoff_reports_total", {"projection": "retrieval", "outcome": "done", "result": "taken"}),
    (
        "kp_handoff_reports_total",
        {"projection": "retrieval", "outcome": "failed", "result": "ignored"},
    ),
]


def sample(name: str, labels: dict[str, str]) -> float:
    return REGISTRY.get_sample_value(name, labels) or 0.0


async def test_a_projection_takes_confirms_and_reports_through_the_routes(api, conn, caplog):
    before = [sample(*c) for c in COUNTERS]
    uid, srv = await document(conn)
    crv = await accept(conn, uid, srv)
    caplog.set_level(logging.INFO, "kp_admission.handoff")
    async with api("retrieval") as http:
        [offer] = await offers(http)
        token = offer.pop("token")
        progress = {"done": 3, "total": 10, "unit": "chunks"}
        working = [{"token": token, "stage": "embed", "progress": progress}]
        progressed = await http.post("/handoff/v1/progress", json={"items": working})
        confirmed = await http.post("/handoff/v1/confirmations", json={"tokens": [token]})
        done = [{"token": token, "outcome": "done"}]
        reported = await http.post("/handoff/v1/reports", json={"items": done})
        again = await http.post("/handoff/v1/confirmations", json={"tokens": [token]})
        failed = [{"token": token, "outcome": "failed", "error": ERROR}]
        late = await http.post("/handoff/v1/reports", json={"items": failed})

    assert offer == {
        "document_uid": uid,
        "resource_id": "res_1",
        "action": "write",
        "kind": "update",
        "source_revision_id": srv,
        "canonical_revision_id": crv,
    }
    assert len(token) <= 512
    assert (progressed.status_code, progressed.json()) == (200, {"results": [{"result": "taken"}]})
    assert confirmed.json() == {"answers": [{"answer": "write", "write_within_s": 60}]}
    assert reported.json() == {"results": [{"result": "taken"}]}
    assert again.json() == {"answers": [{"answer": "done"}]}  # no write_within_s
    assert late.json() == {"results": [{"result": "ignored"}]}

    lines = [r for r in caplog.records if r.name == "kp_admission.handoff"]
    assert [r.correlation["operation"] for r in lines] == [  # type: ignore[attr-defined]
        "take",
        "working",
        "confirm",
        "report",
        "confirm",
        "report",
    ]
    first = lines[0].correlation  # type: ignore[attr-defined]
    assert first["projection"] == "retrieval"
    assert first["items"] == [
        {
            "document_uid": uid,
            "resource_id": "res_1",
            "seq": 1,
            "action": "write",
            "kind": "update",
            "result": "offered",
        }
    ]
    logged = " ".join(str(r.__dict__) for r in lines)
    assert token not in logged and token.split(".")[2] not in logged and "s3cr3t" not in logged
    counted = {"operation": "take", "status": "200"}
    assert REGISTRY.get_sample_value("kp_api_calls_total", counted)
    assert [sample(*c) for c in COUNTERS] == [b + 1 for b in before]
    assert lines[5].correlation["items"][0]["reason"] == "TOO_LONG"  # type: ignore[attr-defined]


async def test_a_kept_tokens_confirm_through_the_route_gets_write_and_the_later_one_follows(
    api, conn, caplog
):
    """§7.4 Kept offers (#520): the token of an offer a later Source Revision kept is confirmed
    `write` and its `done` taken; the later revision is offered next. The lines say `kept`."""
    uid, srv = await document(conn)
    crv = await accept(conn, uid, srv)
    caplog.set_level(logging.INFO, "kp_admission.handoff")
    seen = len(caplog.records)
    async with api("retrieval") as http:
        [offer] = await offers(http)
        later = await accept(conn, uid, await newer(conn, uid))
        none = await offers(http)
        confirmed = await http.post("/handoff/v1/confirmations", json={"tokens": [offer["token"]]})
        done = [{"token": offer["token"], "outcome": "done"}]
        reported = await http.post("/handoff/v1/reports", json={"items": done})
        [following] = await offers(http)

    assert (offer["canonical_revision_id"], none) == (crv, [])
    assert confirmed.json() == {"answers": [{"answer": "write", "write_within_s": 60}]}
    assert reported.json() == {"results": [{"result": "taken"}]}
    assert (following["canonical_revision_id"], following["kind"]) == (later, "update")
    lines = [r.correlation for r in caplog.records[seen:] if r.name == "kp_admission.handoff"]
    kept = [(c["operation"], i["seq"]) for c in lines for i in c["items"] if i.get("kept")]
    assert kept == [("confirm", 1), ("report", 1)]


async def test_a_removals_only_take_through_the_route_offers_only_the_removals(api, conn):
    """#476: `removals_only` true in the body offers the removals alone; absent or false, as
    before; the OpenAPI document names it, a boolean that defaults to false."""
    [gone] = await removals_owed(conn)
    kept, srv = await document(conn)
    await accept(conn, kept, srv)
    async with api("retrieval") as http:
        removals = await http.post("/handoff/v1/offers", json={"limit": 10, "removals_only": True})
        stated = await http.post("/handoff/v1/offers", json={"limit": 10, "removals_only": False})
        schema = (await http.get("/openapi.json")).json()["components"]["schemas"]["TakeBody"]

    assert removals.status_code == 200, removals.text
    assert [(o["document_uid"], o["action"]) for o in removals.json()["offers"]] == [
        (gone, "remove")
    ]
    assert [(o["document_uid"], o["action"]) for o in stated.json()["offers"]] == [(kept, "write")]
    assert schema["properties"]["removals_only"]["type"] == "boolean"
    assert schema["properties"]["removals_only"]["default"] is False
    assert schema["required"] == ["limit"]


async def test_foreign_or_forged_token_fails_the_whole_call_and_changes_nothing(api, conn):
    await accept(conn, *await document(conn, "retrieval", "wiki"))
    async with api("retrieval") as http, api("wiki") as wiki:
        [mine] = await offers(http)
        [theirs] = await offers(wiki)
        token = mine["token"]
        version, body, mac = token.split(".")
        forged = f"{version}.{body}.{mac[:-2]}{'AA' if mac[-2:] != 'AA' else 'BB'}"
        assert (await http.post("/handoff/v1/confirmations", json={"tokens": [token]})).json() == {
            "answers": [{"answer": "write", "write_within_s": 60}]
        }

        refused = []
        for bad in (theirs["token"], forged, "v1.e30.AAAA", "not a token"):
            done = [{"token": token, "outcome": "done"}, {"token": bad, "outcome": "done"}]
            refused.append(await http.post("/handoff/v1/reports", json={"items": done}))
            refused.append(
                await http.post("/handoff/v1/progress", json={"items": [{"token": bad}]})
            )
            refused.append(
                await http.post("/handoff/v1/confirmations", json={"tokens": [token, bad]})
            )
        still = await http.post("/handoff/v1/confirmations", json={"tokens": [token]})

    assert {r.status_code for r in refused} == {400}
    assert {r.json()["error"]["status"] for r in refused} == {"INVALID_ARGUMENT"}
    assert {r.json()["error"]["message"] for r in refused} == {
        "tokens: a token another projection took",
        "tokens: a token whose signature fails",
        "tokens: a token the platform did not sign",
    }
    assert all(token not in r.text for r in refused)
    # The reports refused with them took nothing: the write is still let through, not done.
    assert still.json()["answers"][0]["answer"] == "write"


@pytest.mark.parametrize(
    "path, body",
    [
        ("offers", {"limit": 0}),
        ("offers", {"limit": 1001}),
        ("offers", {"limit": "10"}),
        ("offers", {}),
        ("offers", {"removals_only": True}),
        ("offers", {"limit": 1, "removals_only": "true"}),
        ("offers", {"limit": 1, "removals_only": 1}),
        ("progress", {"items": []}),
        ("progress", {"items": [{"token": "t", "stage": "a", "extra": 1}]}),
        ("confirmations", {"tokens": []}),
        ("confirmations", {"tokens": ["t" * 513]}),
        ("confirmations", {"tokens": ["t"] * 1001}),
        ("reports", {"items": [{"token": "t", "outcome": "failed"}]}),
        ("reports", {"items": [{"token": "t", "outcome": "skipped"}]}),
        ("reports", {"items": [{"token": "t", "outcome": "done", "error": ERROR}]}),
        ("reports", {"items": [{"token": "t", "outcome": "lost"}]}),
    ],
)
async def test_a_body_that_breaks_the_shapes_is_400(api, path, body):
    async with api("retrieval") as http:
        response = await http.post(f"/handoff/v1/{path}", json=body)
    assert (response.status_code, response.json()["error"]["status"]) == (400, "INVALID_ARGUMENT")


async def test_only_a_registered_projection_calls(api):
    async with api(None) as nobody, api("someone") as other, api("canonical") as canonical:
        statuses = [
            (await nobody.post("/handoff/v1/offers", json={"limit": 1})).status_code,
            (await other.post("/handoff/v1/offers", json={"limit": 1})).status_code,
            (await canonical.post("/handoff/v1/offers", json={"limit": 1})).status_code,
            # The caller is judged before its body.
            (await canonical.post("/handoff/v1/offers", json={"limit": 0})).status_code,
            (await canonical.post("/handoff/v1/reports", json={"items": []})).status_code,
        ]
    assert statuses == [401, 401, 403, 403, 403]


async def test_a_team_declares_a_reset_and_a_redo_and_reads_its_summary(api, conn):
    await accept(conn, *await document(conn))
    async with api("retrieval") as http:
        before = await http.get("/handoff/v1/summary")
        reset = await http.post("/handoff/v1/resets", json={"number": 1})
        again = await http.post("/handoff/v1/resets", json={"number": 1})
        redo = await http.post("/handoff/v1/redos", json={"number": 3})
        stale = await http.post("/handoff/v1/redos", json={"number": 2})
        after = await http.get("/handoff/v1/summary")
        shapes = [
            await http.post("/handoff/v1/resets", json={"number": 0}),
            await http.post("/handoff/v1/resets", json={"number": "1"}),
            await http.post("/handoff/v1/redos", json={}),
        ]

    assert before.json() == {
        "owed": {"removal": 0, "update": 1, "redo": 0, "bulk": 0},
        "raising": 1,  # no declare run has walked the Source's profile yet
        "reset_pending": 0,
        "redo_pending": 0,
        "redo_count": 1,
        "stopped": 0,
        "declarations": {"reset": 0, "redo": 0},
        "registration": {
            "wait_s": 1800,
            "removal_wait_s": 120,
            "write_window_s": 60,
            "max_failed_reports": 8,  # the default: RETRIEVAL leaves it out
        },
    }
    assert (reset.status_code, reset.json()) == (200, {"applied": True, "records": 1})
    assert again.json() == {"applied": False, "records": 0}
    assert redo.json() == {"applied": True, "records": 1}
    assert (stale.status_code, stale.json()["error"]["details"][0]["reason"]) == (
        409,
        "DECLARATION_STALE",
    )
    summary = after.json()
    assert (summary["declarations"], summary["reset_pending"], summary["raising"]) == (
        {"reset": 1, "redo": 3},
        1,
        1,
    )
    assert [r.status_code for r in shapes] == [400] * 3
    counted = {"operation": "declare_reset", "status": "200"}
    assert REGISTRY.get_sample_value("kp_api_calls_total", counted)


async def test_the_handoff_answers_503_while_a_declared_restore_is_not_applied(api, conn):
    await accept(conn, *await document(conn))
    calls = [
        ("POST", "offers", {"limit": 1}),
        ("POST", "progress", {"items": [{"token": "t"}]}),
        ("POST", "confirmations", {"tokens": ["t"]}),
        ("POST", "reports", {"items": [{"token": "t", "outcome": "done"}]}),
        ("POST", "resets", {"number": 1}),
        ("POST", "redos", {"number": 1}),
        ("GET", "summary", None),
    ]
    async with api("retrieval", restore=1) as http, api("canonical", restore=1) as canonical:
        pending = [
            await http.request(method, f"/handoff/v1/{path}", json=body)
            for method, path, body in calls
        ]
        forbidden = await canonical.post("/handoff/v1/offers", json={"limit": 1})
        await handoff_declare.run(conn, handoff_declare.Declarations(restore=1), datetime.now(UTC))
        applied = await http.post("/handoff/v1/offers", json={"limit": 1})

    assert {(r.status_code, r.json()["error"]["status"]) for r in pending} == {(503, "UNAVAILABLE")}
    assert forbidden.status_code == 403
    assert (applied.status_code, applied.json()) == (200, {"offers": []})  # its 300 s pause


def test_an_api_exports_each_projections_stops_at_0_before_any_stop(dsn):
    """#479: kp_handoff_stops_total{projection} exists from the api's start, so the first stop
    after a restart is an increase from 0 that an alert's increase() sees; canonical processing
    is not a projection and has none."""
    first = RETRIEVAL.model_copy(update={"pipeline_id": "kp-first", "track": "first-stop"})
    pool = AsyncConnectionPool(dsn, open=False)
    app(FakeAuthorizer(), {}, {}, pool, INTAKE, pipelines={"a": first, "b": CANONICAL})

    exported = generate_latest(REGISTRY).decode()
    assert 'kp_handoff_stops_total{projection="first-stop"} 0.0' in exported
    assert 'kp_handoff_offers_keep_ended_total{projection="first-stop"} 0.0' in exported  # #520
    assert 'kp_handoff_stops_total{projection="canonical"}' not in exported
