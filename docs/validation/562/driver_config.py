"""Prints #510's driver config for the #562 rehearsal: #541's, with the api and the query endpoint
reached through kubectl port-forward (docs/validation/510/README.md, a deployed instance), and in
`about` the source commit and HEAD of each product-repo clone and the image IDs the pods report.
Needs KUBECONFIG set to the rehearsal's cluster.

    .venv/bin/python docs/validation/562/driver_config.py CLONES > CONFIG   # CLONES: the 3 clones' dir
"""

import json
import re
import subprocess
import sys
from pathlib import Path


def run(*args: str) -> str:
    return subprocess.run(args, capture_output=True, text=True, check=True).stdout.strip()


def image_id(selector: str) -> str:
    return run("kubectl", "-n", "kp", "get", "pod", "-l", selector, "-o",
               "jsonpath={.items[0].status.containerStatuses[0].imageID}")  # fmt: skip


def clone(path: Path) -> dict[str, str]:
    source = re.search(r"commit `([0-9a-f]{40})`", (path / "SOURCE.md").read_text())
    return {"head": run("git", "-C", str(path), "rev-parse", "HEAD"),
            "source": source.group(1) if source else ""}  # fmt: skip


clones = Path(sys.argv[1])
print(json.dumps({
    "platform_url": "https://kp-e2e.example",
    "local_http": "http://127.0.0.1:18782",
    "source_credential": "rehearsal-source",
    "reference": "retrieval",
    "per_document": {"projection": "e2e-per-document", "credential": "rehearsal-per-document"},
    "per_resource": {"projection": "e2e-per-resource", "credential": "rehearsal-per-resource"},
    "query_url": "http://127.0.0.1:18783",
    "query_token": "rehearsal-user",
    "temporal": {"address": "127.0.0.1:18711", "namespace": "e2e-owners"},
    "control": {"source_credential": "rehearsal-control", "projection": "e2e-absent"},
    "formats": ["pdf", "markdown"],
    "about": {
        "ticket": "#562",
        "where": "kind cluster kp-562, chart from the knowledge-platform-chart clone",
        "kubernetes": json.loads(run("kubectl", "version", "-o", "json"))["serverVersion"][
            "gitVersion"
        ],
        "product_repos": {name: clone(clones / name) for name in
                          ("kp-admission", "kp-canonicalization", "knowledge-platform-chart")},
        "rig_commit": run("git", "rev-parse", "HEAD"),
        "models": "strict stand-in (docs/validation/562/models.py), site names only",
        "images": {
            "kp-admission": image_id("app.kubernetes.io/component=api"),
            "kp-canonicalization": image_id("kp.queue=inference,kp.profile=paper-pdf-1"),
        },
        "cronjobs": "chart defaults: enforce, declare and apply-adoption every minute,"
        " scan and reconcile every 5",
    },
}, indent=1))  # fmt: skip
