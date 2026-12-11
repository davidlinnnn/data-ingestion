"""The strict model stand-in of the #562 rehearsal: #510's fixed answers (tools.e2e.up.StandIn),
but each service serves its model under one site name only, as the company's endpoints do, and
answers 404 to any other name, the Processing Profile's included. The values point each service
at its own path prefix of one port (values-562.yaml): /vlm/v1, /summary/v1, /d3. GET
{prefix}/models lists the name for vlm and summary (guide 6.9, the served model name). Every POST
is logged as one JSON line: service, model sent, status.

    .venv/bin/python docs/validation/562/models.py [PORT]   # default 18703
"""

import io
import json
import sys
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from tools.e2e.up import StandIn  # noqa: E402

NAMES = {"vlm": "site-vlm-a", "summary": "site-summary-a", "d3": "site-d3-a"}


class Strict(StandIn):
    def service(self) -> str | None:
        return next((s for s in NAMES if self.path.startswith(f"/{s}/")), None)

    def answer(self, status: int, body: dict) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self) -> None:
        raw = self.rfile.read(int(self.headers["content-length"]))
        service, model = self.service(), json.loads(raw).get("model")
        ok = service is not None and model == NAMES[service]
        print(json.dumps({"service": service, "path": self.path, "model": model,
                          "status": 200 if ok else 404}), flush=True)  # fmt: skip
        if not ok:
            self.answer(404, {"error": {"message": f"The model `{model}` does not exist."}})
            return
        self.rfile = io.BytesIO(raw)
        super().do_POST()

    def do_GET(self) -> None:
        service = self.service()
        if service in ("vlm", "summary") and self.path.rstrip("/").endswith("/models"):
            self.answer(200, {"object": "list", "data": [{"id": NAMES[service], "object": "model"}]})
        else:
            self.answer(404, {"error": {"message": "not found"}})


port = int(sys.argv[1]) if len(sys.argv) > 1 else 18703
print(json.dumps({"listening": port, "names": NAMES}), flush=True)
ThreadingHTTPServer(("0.0.0.0", port), Strict).serve_forever()
