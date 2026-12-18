"""#510: one local Knowledge Platform for the end-to-end flow, and the flow's one command.

    scripts/heavy-lock e2e -- .venv/bin/python -m tools.e2e.up --run     # start, run all, stop
    .venv/bin/python -m tools.e2e.up --formats markdown                  # start and wait (Ctrl-C)

It starts PostgreSQL and the S3 stand-in (containers `kp-e2e-<run>-*`), a Temporal dev server,
the model stand-in, the `api`, the dispatcher, the canonical workers of each format, the
reference projection (puller and query) and loops for the CronJob roles, then writes
OUT/config.json: everything `tools.e2e.run` needs. With `--run` it runs that driver (arguments
after `--run` go to it) and exits with its code; without, it waits for SIGINT or SIGTERM.

Ports are --port-base (default 18500) plus: 0 S3, 1 and 2 Temporal, 3 model stand-in, 4 api,
5 api metrics, 6 puller metrics, 7 query, 8 query metrics, 9 PostgreSQL. It refuses to start
when one is taken, and on exit stops only the processes and containers it started.

`--models fake` (default) answers the VLM, the summary and d3 with the tests' fixed answers;
`--models real` passes the caller's KP_VLM_*, KP_SUMMARY_* and KP_D3_* settings to the workers.
PDF uses the bundled paper-pdf@1 and Markdown the bundled markdown@1.
"""

import argparse
import base64
import hashlib
import json
import os
import re
import secrets
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import psycopg
import yaml

from kp_admission import SCHEMA
from kp_canonicalization.ports.inference import completion
from kp_canonicalization.ports.object_store import S3ObjectStore
from kp_canonicalization.workflow import SEARCH_ATTRIBUTES
from tests import d3 as d3_fake
from tests import summary as summary_fake
from tests import vlm as vlm_fake

REPO = Path(__file__).resolve().parents[2]
BIN = REPO / ".venv/bin"
TENANT, SOURCE, CONTROL_SOURCE = "t1", "e2e", "e2e-control"
REFERENCE, PER_DOCUMENT, PER_RESOURCE, ABSENT = (
    "retrieval",
    "e2e-per-document",
    "e2e-per-resource",
    "e2e-absent",
)
PUBLIC = "https://kp-e2e.example"  # the api wants an https origin; the driver maps it to the port
OWNERS_NAMESPACE = "e2e-owners"
# the window differs from the wait: a stall's time then tells which of the two ended (#625)
HANDOFF = {"wait_s": 120, "removal_wait_s": 60, "write_window_s": 75}
LOOPS = {"enforce": 5, "declare": 5, "scan": 30, "reconcile": 30}  # seconds; CronJobs when deployed
FORMATS = {
    "pdf": (
        "application/pdf",
        "paper-pdf@1",
        REPO / "src/kp_canonicalization/profiles/paper-pdf@1.yaml",
        ("orchestration", "inference", "vlm", "summary", "d3"),
    ),
    "markdown": (
        "text/markdown",
        "markdown@1",
        REPO / "src/kp_canonicalization/profiles/markdown@1.yaml",
        ("orchestration", "inference", "vlm", "summary"),
    ),
}


# #638: a word in a request makes the stand-in fail it, for that service only
FAULT = re.compile(rb"kpfault(vlm|summary|d3)(503|401|400|invalid|hold)([0-9a-f]{6})")
HOLD_LIMIT_S = 300  # a held answer goes out by itself after this: a driver that died holds none


class Faults:
    """The faults the stand-in applied, by marker, and the markers held back or healed. The
    driver reads and steers them through the stand-in's /e2e/ routes (DESIGN.md §12.1)."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.applied: dict[str, int] = {}
        self.healed: set[str] = set()
        self.released: dict[str, threading.Event] = {}
        self.held: set[str] = set()

    def find(self, service: str, body: bytes, request: dict) -> tuple[str, str] | None:
        """The (marker, action) of the first marker for `service` in the request, its data URLs
        decoded (a VLM request carries only an image), unless the marker is healed."""
        with self.lock:
            healed = set(self.healed)
        texts = [body]
        if service == "vlm":
            texts += [base64.b64decode(u.split(",", 1)[1]) for u in vlm_fake.images(request)]
        for text in texts:
            for match in FAULT.finditer(text):
                marker = match.group(0).decode()
                if match.group(1).decode() == service and marker not in healed:
                    return marker, match.group(2).decode()
        return None

    def apply(self, marker: str) -> None:
        with self.lock:
            self.applied[marker] = self.applied.get(marker, 0) + 1

    def hold(self, marker: str) -> None:
        with self.lock:
            released = self.released.setdefault(marker, threading.Event())
            self.held.add(marker)
        released.wait(HOLD_LIMIT_S)
        with self.lock:
            self.held.discard(marker)

    def state(self) -> dict:
        with self.lock:
            return {
                m: {"applied": n, "held": m in self.held, "healed": m in self.healed}
                for m, n in self.applied.items()
            }

    def steer(self, action: str, marker: str) -> None:
        with self.lock:
            if action == "heal":
                self.healed.add(marker)
            self.released.setdefault(marker, threading.Event()).set()


class StandIn(BaseHTTPRequestHandler):
    """The models, with fixed answers: d3's System One, tests.vlm's answer for a VLM schema,
    else the summary fake's (OpenAI-compatible). A request holding a `kpfault` marker of its
    service gets that marker's fault instead: the HTTP status 503, 401 or 400, an answer that is
    not JSON (`invalid`), or its answer held back until the driver releases it (`hold`).
    GET /e2e/faults, POST /e2e/release/<marker> and POST /e2e/heal/<marker> are the driver's."""

    faults = Faults()

    def do_GET(self) -> None:
        if self.path != "/e2e/faults":
            return self.answer(404, b"{}")
        self.answer(200, json.dumps(self.faults.state()).encode())

    def do_POST(self) -> None:
        raw = self.rfile.read(int(self.headers["content-length"] or 0))
        if self.path.startswith("/e2e/"):
            _, _, action, marker = (self.path.split("/", 3) + ["", ""])[:4]
            if action not in ("release", "heal") or not FAULT.fullmatch(marker.encode()):
                return self.answer(404, b"{}")
            self.faults.steer(action, marker)
            return self.answer(204, b"")
        request = json.loads(raw)
        if self.path.endswith("/v1/systemone"):
            service = "d3"
        elif vlm_fake.schema_name(request) in vlm_fake.CANNED:
            service = "vlm"
        else:
            service = "summary"
        fault = self.faults.find(service, raw, request)
        if fault:
            marker, action = fault
            self.faults.apply(marker)
            if action.isdigit():
                return self.answer(int(action), b'{"error": {"message": "stand-in fault"}}')
            if action == "invalid":
                return self.answer(200, completion("{not json").body)
            self.faults.hold(marker)
        if service == "d3":
            body = d3_fake.system_one(request, 0.99).body
        elif service == "vlm":
            body = vlm_fake.canned(request).body
        else:
            body = summary_fake.reply(summary_fake.answer(request)).body
        self.answer(200, body)

    def answer(self, code: int, body: bytes) -> None:
        self.send_response(code)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args) -> None:
        pass


def taken(port: int) -> bool:
    with socket.socket() as probe:
        return probe.connect_ex(("127.0.0.1", port)) == 0


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def wait_for(what: str, ready, seconds: float = 90) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            if ready():
                return
        except (OSError, psycopg.OperationalError):
            pass
        time.sleep(0.2)
    raise SystemExit(f"{what} did not start in {seconds:.0f} s")


class Stack:
    def __init__(
        self,
        out: Path,
        base: int,
        formats: list[str],
        models: str,
        profiles: dict[str, Path] | None = None,
        settings: dict[str, dict] | None = None,
    ) -> None:
        """`profiles` and `settings` replace, per format, the profile file its workers load and
        give them a KP_CANONICALIZATION_SETTINGS (docs/validation/510/real.py)."""
        self.out, self.base, self.formats, self.models = out, base, formats, models
        self.profiles, self.settings = profiles or {}, settings or {}
        self.run = secrets.token_hex(3)
        self.processes: list[subprocess.Popen] = []
        self.containers: list[str] = []
        self.stopping = threading.Event()
        self.loops: list[threading.Thread] = []

    def port(self, offset: int) -> int:
        return self.base + offset

    def spawn(self, name: str, command: list[str], env: dict) -> subprocess.Popen:
        log = (self.out / f"{name}.log").open("w")
        process = subprocess.Popen(command, cwd=REPO, env=env, stdout=log, stderr=subprocess.STDOUT)
        self.processes.append(process)
        return process

    def container(self, name: str, arguments: list[str]) -> None:
        full = f"kp-e2e-{self.run}-{name}"
        subprocess.run(
            ["docker", "run", "-d", "--rm", "--name", full, *arguments],
            check=True,
            capture_output=True,
        )
        self.containers.append(full)

    def admission(self, env: dict, *arguments: str) -> str:
        done = subprocess.run(
            [str(BIN / "kp-admission"), *arguments],
            env=env,
            cwd=REPO,
            capture_output=True,
            text=True,
        )
        if done.returncode:
            raise SystemExit(f"kp-admission {' '.join(arguments)}: {done.stderr[-2000:]}")
        return done.stdout

    def loop(self, role: str, every: float, env: dict) -> None:
        log = (self.out / f"loop-{role}.log").open("w")
        while not self.stopping.wait(every):
            subprocess.run(
                [str(BIN / "kp-admission"), role],
                env=env,
                cwd=REPO,
                stdout=log,
                stderr=subprocess.STDOUT,
            )

    def __enter__(self) -> dict:
        if busy := [self.port(n) for n in range(10) if taken(self.port(n))]:
            raise SystemExit(f"ports taken: {busy}; choose another --port-base")
        try:
            return self.start()
        except BaseException:
            self.__exit__()
            raise

    def start(self) -> dict:
        p, out = self.port, self.out
        s3 = yaml.safe_load((REPO / "tests/s3/compose.yaml").read_text())["services"]["rustfs"]
        self.container(
            "s3",
            [
                "-p",
                f"127.0.0.1:{p(0)}:9000",
                *[a for k, v in s3["environment"].items() for a in ("-e", f"{k}={v}")],
                s3["image"],
            ],
        )
        self.container(
            "pg",
            ["-p", f"127.0.0.1:{p(9)}:5432", "-e", "POSTGRES_PASSWORD=kp", "postgres:17.10-alpine"],
        )
        temporal = f"127.0.0.1:{p(1)}"
        flags = [
            a
            for key in SEARCH_ATTRIBUTES.values()
            for a in ("--search-attribute", f"{key.name}=Keyword")
        ]
        self.spawn(
            "temporal",
            [
                "temporal",
                "server",
                "start-dev",
                "--headless",
                "--port",
                str(p(1)),
                "--ui-port",
                str(p(2)),
                "--db-filename",
                str(out / "temporal.db"),
                "--namespace",
                OWNERS_NAMESPACE,
                "--log-level",
                "warn",
                *flags,
            ],
            dict(os.environ),
        )
        server = ThreadingHTTPServer(("127.0.0.1", p(3)), StandIn)
        threading.Thread(target=server.serve_forever, daemon=True).start()

        postgres = f"postgresql://postgres:kp@127.0.0.1:{p(9)}"

        wait_for("PostgreSQL", lambda: psycopg.connect(f"{postgres}/postgres").close() or True)
        with psycopg.connect(f"{postgres}/postgres", autocommit=True) as conn:
            conn.execute("CREATE DATABASE admission")
            conn.execute("CREATE DATABASE projection")
        with psycopg.connect(f"{postgres}/admission", autocommit=True) as conn:
            conn.execute(SCHEMA)
        wait_for(
            "the S3 stand-in",
            lambda: urllib.request.urlopen(f"http://127.0.0.1:{p(0)}/health", timeout=2),
        )
        wait_for("Temporal", lambda: taken(p(1)))

        api = f"http://127.0.0.1:{p(4)}"
        tokens = {
            name: secrets.token_urlsafe(24)
            for name in (
                "source",
                "control",
                "reader",
                "canonical",
                "user",
                REFERENCE,
                PER_DOCUMENT,
                PER_RESOURCE,
                ABSENT,
            )
        }
        projections = (REFERENCE, PER_DOCUMENT, PER_RESOURCE, ABSENT)
        scopes = ["submit", "manage_relations"]
        base = {
            **os.environ,
            "HF_HUB_OFFLINE": "1",
            "KP_S3_ENDPOINT": f"http://127.0.0.1:{p(0)}",
            "KP_S3_BUCKET": "kp-e2e",
            "AWS_ACCESS_KEY_ID": s3["environment"]["RUSTFS_ACCESS_KEY"],
            "AWS_SECRET_ACCESS_KEY": s3["environment"]["RUSTFS_SECRET_KEY"],
            "TEMPORAL_ADDRESS": temporal,
        }
        os.environ.update(
            {
                k: base[k]
                for k in (
                    "KP_S3_ENDPOINT",
                    "KP_S3_BUCKET",
                    "AWS_ACCESS_KEY_ID",
                    "AWS_SECRET_ACCESS_KEY",
                )
            }
        )
        S3ObjectStore.from_env().client.create_bucket(Bucket="kp-e2e")
        admission = base | {
            "KP_ADMISSION_DATABASE_URL": f"{postgres}/admission",
            "KP_AUTHZ_PROVIDER": "allow-all",
            "KP_DEPLOYMENT": "pilot",
            "KP_ADMISSION_API_PORT": str(p(4)),
            "KP_ADMISSION_PUBLIC_URL": PUBLIC,
            "KP_HANDOFF_DECLARATIONS": "{}",
            "KP_CREDENTIALS": json.dumps(
                {
                    digest(tokens["source"]): {
                        "credential_id": "e2e-1",
                        "tenant_id": TENANT,
                        "source_id": SOURCE,
                        "scopes": scopes,
                    },
                    digest(tokens["control"]): {
                        "credential_id": "e2e-2",
                        "tenant_id": TENANT,
                        "source_id": CONTROL_SOURCE,
                        "scopes": scopes,
                    },
                    digest(tokens["reader"]): {  # scenario 16: the main Source's reads
                        "credential_id": "e2e-3",
                        "tenant_id": TENANT,
                        "source_id": SOURCE,
                        "scopes": ["read"],
                    },
                }
            ),
            "KP_PIPELINES": json.dumps(
                {
                    digest(tokens["canonical"]): {
                        "pipeline_id": "kp-canonicalization",
                        "track": "canonical",
                        "stages": ["prepare", "parse", "enrich", "finalize"],
                        "start_deadline_s": 1800,
                        "update_interval_s": 1800,
                    },
                    **{
                        digest(tokens[n]): {"pipeline_id": n, "track": n} | HANDOFF
                        for n in projections
                    },
                }
            ),
            "KP_AUTHZ_PEP_CREDENTIALS": json.dumps({digest(tokens[n]): n for n in projections}),
        }
        for name in self.formats:
            media_type, version, _, _ = FORMATS[name]
            self.admission(admission, "adopt", "--tenant", TENANT, media_type, version)
        self.admission(
            admission,
            "set-profile",
            "--tenant",
            TENANT,
            SOURCE,
            REFERENCE,
            PER_DOCUMENT,
            PER_RESOURCE,
        )
        self.admission(admission, "set-profile", "--tenant", TENANT, CONTROL_SOURCE, ABSENT)
        self.spawn(
            "api", [str(BIN / "kp-admission"), "api", "--metrics-port", str(p(5))], admission
        )
        self.spawn("dispatcher", [str(BIN / "kp-admission"), "dispatcher"], admission)
        wait_for("the api", lambda: taken(p(4)))
        for role, every in LOOPS.items():
            thread = threading.Thread(target=self.loop, args=(role, every, admission))
            thread.start()
            self.loops.append(thread)

        models = (
            {}
            if self.models == "real"
            else {f"KP_{m}_BASE_URL": f"http://127.0.0.1:{p(3)}" for m in ("VLM", "SUMMARY", "D3")}
        )
        # one value per family (#516): the caller's would make the other family's workers exit 2
        base.pop("KP_CANONICALIZATION_SETTINGS", None)
        worker = (
            base | models | {"KP_ADMISSION_URL": api, "KP_ADMISSION_TOKEN": tokens["canonical"]}
        )
        profiles, waiting = {}, []
        for name in self.formats:
            _, version, profile, queues = FORMATS[name]
            profile = self.profiles.get(name) or profile
            mine = worker | (
                {"KP_CANONICALIZATION_SETTINGS": json.dumps(self.settings[name])}
                if name in self.settings
                else {}
            )
            profiles[version] = {
                "file": str(profile.relative_to(REPO))
                if profile.is_relative_to(REPO)
                else profile.name,
                "sha256": hashlib.sha256(profile.read_bytes()).hexdigest(),
            }
            for queue in queues:
                log = out / f"worker-{name}-{queue}.log"
                process = self.spawn(
                    log.stem,
                    [
                        str(BIN / "kp-canonicalization"),
                        "worker",
                        "--queue",
                        queue,
                        "--profile",
                        str(profile),
                    ],
                    mine,
                )
                waiting.append((log, process, f"on {version.replace('@', '-')}.{queue}"))
        for log, process, line in waiting:

            def polling(log=log, process=process, line=line) -> bool:
                if process.poll() is not None:
                    raise SystemExit(f"{log.stem} exited: {log.read_text()[-2000:]}")
                return line in log.read_text()

            wait_for(log.stem, polling, 300)

        projection = base | {
            "KP_PLATFORM_URL": api,
            "KP_PROJECTION_CREDENTIAL": tokens[REFERENCE],
            "KP_PROJECTION_NAME": REFERENCE,
            "KP_PROJECTION_DATABASE_URL": f"{postgres}/projection",
            "KP_PROJECTION_METRICS_PORT": str(p(6)),
            "KP_QUERY_PORT": str(p(7)),
            "KP_QUERY_METRICS_PORT": str(p(8)),
            "KP_QUERY_USERS": json.dumps({digest(tokens["user"]): "e2e-user"}),
        }
        self.spawn("projection", [str(BIN / "kp-reference-projection")], projection)
        wait_for("the reference projection", lambda: taken(p(6)))
        self.spawn("query", [str(BIN / "kp-reference-projection-query")], projection)
        wait_for("the query", lambda: taken(p(7)))

        commit = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=REPO, capture_output=True, text=True, check=True
        ).stdout.strip()
        dirty = bool(
            subprocess.run(
                ["git", "status", "--porcelain"], cwd=REPO, capture_output=True, text=True
            ).stdout.strip()
        )
        return {
            "platform_url": PUBLIC,
            "local_http": api,
            "metrics_url": f"http://127.0.0.1:{p(5)}/metrics",
            "source_credential": tokens["source"],
            "read_credential": tokens["reader"],
            "reference": REFERENCE,
            "per_document": {"projection": PER_DOCUMENT, "credential": tokens[PER_DOCUMENT]},
            "per_resource": {"projection": PER_RESOURCE, "credential": tokens[PER_RESOURCE]},
            "query_url": f"http://127.0.0.1:{p(7)}",
            "query_token": tokens["user"],
            "temporal": {"address": temporal, "namespace": OWNERS_NAMESPACE},
            "control": {"source_credential": tokens["control"], "projection": ABSENT},
            # #638: the stand-in's fault routes and the object store, local only
            "models_url": f"http://127.0.0.1:{p(3)}",
            "object_store": {
                "endpoint": base["KP_S3_ENDPOINT"],
                "bucket": base["KP_S3_BUCKET"],
                "access_key_id": base["AWS_ACCESS_KEY_ID"],
                "secret_access_key": base["AWS_SECRET_ACCESS_KEY"],
            },
            "formats": self.formats,
            "about": {
                "commit": commit,
                "uncommitted_changes": dirty,
                "models": self.models,
                "profiles": profiles,
                "settings": self.settings,
                "loops_s": LOOPS,
                "handoff": HANDOFF,
            },
        }

    def __exit__(self, *exc) -> None:
        self.stopping.set()
        for thread in self.loops:  # a role's run in flight ends before its database goes
            thread.join(timeout=60)
        for process in reversed(self.processes):
            if process.poll() is None:
                process.terminate()
        for process in self.processes:
            try:
                process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                process.kill()
        for name in self.containers:
            subprocess.run(["docker", "stop", name], capture_output=True)


def main() -> int:
    parser = argparse.ArgumentParser(prog="tools.e2e.up")
    parser.add_argument("--port-base", type=int, default=18500)
    parser.add_argument("--formats", default="pdf,markdown")
    parser.add_argument("--models", choices=("fake", "real"), default="fake")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--run", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    out = args.out or Path(tempfile.mkdtemp(prefix="kp-e2e-"))
    out.mkdir(parents=True, exist_ok=True)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    with Stack(out, args.port_base, args.formats.split(","), args.models) as config:
        path = out / "config.json"
        path.write_text(json.dumps(config, indent=1) + "\n")
        print(f"up: {path}", flush=True)
        if args.run is None:
            while True:  # until SIGINT or SIGTERM; signal.pause() also returns on SIGCHLD
                time.sleep(3600)
        driver = [sys.executable, "-m", "tools.e2e.run", str(path), *args.run]
        return subprocess.run(driver, cwd=REPO).returncode


if __name__ == "__main__":
    sys.exit(main())
