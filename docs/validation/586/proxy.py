"""#586, run 2: a timing reverse proxy, one listener per service, each forwarding to its upstream
unchanged. For a machine of one's own only, never in front of a company model service.

    uv run python docs/validation/586/proxy.py LOGDIR NAME=PORT=UPSTREAM ...

Needs httpx and uvicorn, which kp-admission's environment has.

Writes LOGDIR/proxy-NAME.jsonl, one line per call, only what profile.py reads: the service's
NAME, wall-clock start and end, status and, for a JSON request that has them, its `model` and
response-format schema name. Never a body or a header: a request body is parsed in memory only
for those two fields, and one that cannot be read so leaves the call as it was (`meta_error`).
"""

import asyncio
import json
import sys
import time
from pathlib import Path

import httpx
import uvicorn

HOP = {
    "host",
    "content-length",
    "connection",
    "keep-alive",
    "transfer-encoding",
    "accept-encoding",
    "proxy-connection",
    "te",
    "upgrade",
}
DROP_BACK = {"content-length", "transfer-encoding", "connection", "content-encoding", "keep-alive"}


def request_meta(body: bytes) -> dict:
    try:
        data = json.loads(body)
    except ValueError:
        return {}
    if not isinstance(data, dict):
        return {}
    meta = {"req_model": data.get("model") if isinstance(data.get("model"), str) else None}
    rf = data.get("response_format")
    if isinstance(rf, dict):
        meta["schema"] = (rf.get("json_schema") or {}).get("name")
    return meta


def metadata(read, body: bytes) -> dict:
    """read(body), or only the error's name: the relayed call never depends on it."""
    try:
        return read(body)
    except Exception as exc:  # noqa: BLE001 - a body of an unexpected shape is only not described
        return {"meta_error": type(exc).__name__}


def make_app(name: str, upstream: str, client: httpx.AsyncClient, log):
    async def app(scope, receive, send):
        if scope["type"] != "http":
            return
        chunks = []
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunks.append(message.get("body", b""))
            if not message.get("more_body"):
                break
        body = b"".join(chunks)
        query = scope.get("query_string", b"").decode()
        url = upstream + scope["path"] + (f"?{query}" if query else "")
        headers = [
            (k.decode(), v.decode()) for k, v in scope["headers"] if k.decode().lower() not in HOP
        ]
        headers.append(("accept-encoding", "identity"))
        rec = {"service": name, "t0": time.time()}
        rec.update(metadata(request_meta, body))
        try:
            r = await client.request(scope["method"], url, content=body, headers=headers)
            data, status = r.content, r.status_code
            back = [
                (k.encode(), v.encode()) for k, v in r.headers.items() if k.lower() not in DROP_BACK
            ]
        except Exception:  # noqa: BLE001 - answered 502, as an unreachable upstream is
            data, status, back = b"", 502, []
        rec.update(t1=time.time(), status=status)
        back.append((b"content-length", str(len(data)).encode()))
        try:
            await send({"type": "http.response.start", "status": status, "headers": back})
            await send({"type": "http.response.body", "body": data})
        except Exception:  # noqa: BLE001 - the caller went away (its deadline): still timed
            pass
        log.write(json.dumps(rec) + "\n")
        log.flush()

    return app


async def main(argv: list[str]) -> None:
    logdir = Path(argv[0])
    servers = []
    for spec in argv[1:]:
        name, port, upstream = spec.split("=", 2)
        client = httpx.AsyncClient(
            timeout=httpx.Timeout(600, connect=10),
            follow_redirects=False,
            limits=httpx.Limits(max_connections=64, max_keepalive_connections=64),
        )
        log = (logdir / f"proxy-{name}.jsonl").open("a")
        config = uvicorn.Config(
            make_app(name, upstream.rstrip("/"), client, log),
            host="127.0.0.1",
            port=int(port),
            lifespan="off",
            access_log=False,
            log_level="warning",
            timeout_keep_alive=75,
        )
        servers.append(uvicorn.Server(config))
    await asyncio.gather(*(s.serve() for s in servers))


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:]))
