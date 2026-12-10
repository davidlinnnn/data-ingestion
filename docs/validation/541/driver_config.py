"""Prints #510's driver config for the rehearsal (#541), with the commit and the image IDs the
cluster's pods report: the evidence names exactly what ran. Needs KUBECONFIG set to the
rehearsal's cluster.

    .venv/bin/python docs/validation/541/driver_config.py > CONFIG
"""

import json
import subprocess


def run(*args: str) -> str:
    return subprocess.run(args, capture_output=True, text=True, check=True).stdout.strip()


def image_id(selector: str) -> str:
    return run("kubectl", "-n", "kp", "get", "pod", "-l", selector, "-o",
               "jsonpath={.items[0].status.containerStatuses[0].imageID}")  # fmt: skip


print(json.dumps({
    "platform_url": "https://kp-e2e.example",
    "local_http": "http://127.0.0.1:18680",
    "source_credential": "rehearsal-source",
    "reference": "retrieval",
    "per_document": {"projection": "e2e-per-document", "credential": "rehearsal-per-document"},
    "per_resource": {"projection": "e2e-per-resource", "credential": "rehearsal-per-resource"},
    "query_url": "http://127.0.0.1:18681",
    "query_token": "rehearsal-user",
    "temporal": {"address": "127.0.0.1:18611", "namespace": "e2e-owners"},
    "control": {"source_credential": "rehearsal-control", "projection": "e2e-absent"},
    "formats": ["pdf", "markdown"],
    "about": {
        "ticket": "#541",
        "where": "kind cluster kp-541, chart deploy/knowledge-platform",
        "kubernetes": json.loads(run("kubectl", "version", "-o", "json"))["serverVersion"][
            "gitVersion"
        ],
        "commit": run("git", "rev-parse", "HEAD"),
        "uncommitted_files": len(run("git", "status", "--porcelain").splitlines()),
        "models": "fake (docs/validation/541/models.py)",
        "images": {
            "kp-admission": image_id("app.kubernetes.io/component=api"),
            "kp-canonicalization": image_id("kp.queue=inference,kp.profile=paper-pdf-1"),
        },
        "cronjobs": "chart defaults: enforce, declare and apply-adoption every minute,"
        " scan and reconcile every 5",
    },
}, indent=1))  # fmt: skip
