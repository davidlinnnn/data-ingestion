"""#476: what an api answers to `take` bodies with and without `removals_only`, for the old
image and the new one side by side (a rolling update, a rollback):

    .venv/bin/python docs/validation/476/coexist.py [--root DIR]

It runs a tree's real `kp_admission.api.app()` in process (httpx's ASGI transport), with a
stub pool and `handoff.take` replaced by a recorder, so the answer is the route's: the body's
validation and what reaches `take`. `--root` is a tree unpacked with `git archive` (`src` and
`tests`), such as `origin/dev` before #476; without it, this tree. Prints one line per body,
and FAILED for a `500` or an answer other than the one the rollout relies on (spec §13): the
old image refuses any body carrying the field with `400` `INVALID_ARGUMENT` and serves
`{"limit"}`; the new one serves all three."""

import asyncio
import sys
from contextlib import asynccontextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if "--root" in sys.argv:
    ROOT = Path(sys.argv[sys.argv.index("--root") + 1]).resolve()
sys.path[:0] = [str(ROOT), str(ROOT / "src")]

import httpx  # noqa: E402

from kp_admission import api as api_module  # noqa: E402
from kp_admission import handoff  # noqa: E402
from tests.admission.authz_fake import FakeAuthorizer  # noqa: E402
from tests.admission.support import INTAKE, PIPELINES, digest  # noqa: E402

BODIES = [
    {"limit": 5},
    {"limit": 5, "removals_only": True},
    {"limit": 5, "removals_only": False},
]


class Cursor:
    async def fetchall(self):
        return [(0,)]  # no restore of the platform's database pending


class Conn:
    async def execute(self, *args, **kwargs):
        return Cursor()


class Pool:
    @asynccontextmanager
    async def connection(self):
        yield Conn()


async def main() -> None:
    reached: list[dict] = []

    async def recorded(conn, pipeline, limit, now, removals_only=None):  # the old take: 4
        call = {"limit": limit} | ({} if removals_only is None else {"removals_only": removals_only})
        reached.append(call)
        return []

    handoff.take = recorded  # the handler resolves handoff.take at call time
    new = "removals_only" in api_module.TakeBody.model_fields
    application = api_module.app(
        FakeAuthorizer(), {}, {}, Pool(), INTAKE, pipelines={digest(t): p for t, p in PIPELINES.items()}
    )
    failed = 0
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(application),
        base_url="http://api",
        headers={"authorization": "Bearer retrieval"},
    ) as http:
        print(f"tree {ROOT.name}: TakeBody has removals_only: {new}")
        for body in BODIES:
            reached.clear()
            r = await http.post("/handoff/v1/offers", json=body)
            try:
                reason = r.json()["error"]["status"] if r.status_code != 200 else None
            except ValueError:  # not JSON, as a 500 may be
                reason = None
            expected = 200 if new or "removals_only" not in body else 400
            ok = r.status_code == expected and (expected == 200 or reason == "INVALID_ARGUMENT")
            failed += not ok
            print(f"{'ok' if ok else 'FAILED'} {body}: {r.status_code} {reason or r.text}; "
                  f"take reached with {reached or 'nothing'}")
    sys.exit(1 if failed else 0)


asyncio.run(main())
