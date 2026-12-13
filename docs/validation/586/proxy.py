"""#586, run 2: a timing reverse proxy, one listener per service, each forwarding to its upstream
unchanged. For a machine of one's own only, never in front of a company model service.

    python proxy.py LOGDIR NAME=PORT=UPSTREAM ...

Needs httpx and uvicorn, which kp-admission's environment has.

Writes LOGDIR/proxy-NAME.jsonl, one line per call: wall-clock start and end, method, path,
status, request and response byte lengths, the request's `model`, response-format schema name,
message and image-part counts, the response's `model` and its `usage` numbers. Never a body or
a header: the bodies are parsed in memory only for those fields.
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


def numbers(x):
    """Only the numeric leaves of a usage object."""
    if isinstance(x, dict):
        out = {k: numbers(v) for k, v in x.items()}
        return {k: v for k, v in out.items() if v not in (None, {})}
    return x if isinstance(x, (int, float)) and not isinstance(x, bool) else None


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
    messages = data.get("messages")
    if isinstance(messages, list):
        meta["messages"] = len(messages)
        meta["image_parts"] = sum(
            1
            for m in messages
            if isinstance(m, dict) and isinstance(m.get("content"), list)
            for p in m["content"]
            if isinstance(p, dict) and p.get("type") == "image_url"
        )
    for key in ("max_tokens", "max_completion_tokens"):
        if isinstance(data.get(key), int):
            meta[key] = data[key]
    return meta


def response_meta(body: bytes) -> dict:
    try:
        data = json.loads(body)
    except ValueError:
        return {}
    if not isinstance(data, dict):
        return {}
    meta = {
        "resp_model": data.get("model") if isinstance(data.get("model"), str) else None,
        "usage": numbers(data.get("usage") or {}),
    }
    choices = data.get("choices")
    if isinstance(choices, list) and choices and isinstance(choices[0], dict):
        meta["finish_reason"] = choices[0].get("finish_reason")
    return meta


def make_app(name: str, upstream: str, client: httpx.AsyncClient, log):
    model = name != "api"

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
        rec = {
            "service": name,
            "method": scope["method"],
            "path": scope["path"] if not model else None,
            "req_bytes": len(body),
            "t0": time.time(),
        }
        if model:
            rec.update(request_meta(body))
        try:
            r = await client.request(scope["method"], url, content=body, headers=headers)
            data, status = r.content, r.status_code
            back = [
                (k.encode(), v.encode()) for k, v in r.headers.items() if k.lower() not in DROP_BACK
            ]
        except Exception as exc:  # noqa: BLE001 - logged, answered 502
            data, status, back = b"", 502, []
            rec["error"] = type(exc).__name__
        rec.update(t1=time.time(), status=status, resp_bytes=len(data))
        if model and 200 <= status < 300:
            rec.update(response_meta(data))
        back.append((b"content-length", str(len(data)).encode()))
        try:
            await send({"type": "http.response.start", "status": status, "headers": back})
            await send({"type": "http.response.body", "body": data})
        except Exception as exc:  # noqa: BLE001 - the caller went away (its deadline)
            rec["client_gone"] = type(exc).__name__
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
