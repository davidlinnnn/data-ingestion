"""The knowledge-platform chart (#541), rendered with the pilot example values: what it renders,
the values it refuses, and deploy/check-config. Needs helm on PATH: skipped without it on a
developer's machine; on CI (GitHub's ubuntu runner ships helm) a missing helm fails instead."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from kp_canonicalization.profile import load_profile

REPO = Path(__file__).parents[1]
CHART = REPO / "deploy/knowledge-platform"
EXAMPLE = REPO / "deploy/pilot-values.example.yaml"
PROFILES = REPO / "src/kp_canonicalization/profiles"
HELM = shutil.which("helm")
if HELM is None and os.environ.get("CI"):
    raise RuntimeError("helm is not on CI's PATH: the chart's tests would be skipped unseen")
pytestmark = pytest.mark.skipif(HELM is None, reason="helm is not on PATH")


def helm(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([str(HELM), *args], capture_output=True, text=True, check=False, cwd=REPO)


def render(*sets: str) -> list[dict]:
    done = helm("template", "kp", str(CHART), "-f", str(EXAMPLE), *sets)
    assert done.returncode == 0, done.stderr
    return [doc for doc in yaml.safe_load_all(done.stdout) if doc]


def pods(objects: list[dict]) -> list[tuple[str, dict]]:
    """(object name, pod spec) of every workload."""
    found = []
    for o in objects:
        if o["kind"] in ("Deployment", "Job"):
            found.append((o["metadata"]["name"], o["spec"]["template"]["spec"]))
        if o["kind"] == "CronJob":
            spec = o["spec"]["jobTemplate"]["spec"]
            found.append((o["metadata"]["name"], spec["template"]["spec"]))
    return found


def env(container: dict) -> dict[str, dict]:
    return {e["name"]: e for e in container.get("env", [])}


def test_the_chart_lints_with_the_example_values():
    done = helm("lint", str(CHART), "-f", str(EXAMPLE))
    assert done.returncode == 0, done.stdout + done.stderr


def test_nothing_needs_a_cluster_level_install_a_hook_or_root():
    objects = render()
    kinds = {o["kind"] for o in objects}
    assert kinds <= {"ConfigMap", "Service", "Deployment", "CronJob", "Job"}, kinds
    for o in objects:
        annotations = o["metadata"].get("annotations") or {}
        assert not [a for a in annotations if "hook" in a], o["metadata"]["name"]
    for name, spec in pods(objects):
        assert spec["securityContext"]["runAsNonRoot"] is True, name
        for c in spec["containers"]:
            assert c["securityContext"]["allowPrivilegeEscalation"] is False, name
            assert c["command"], name  # the chart names every command (#540, #541)
            assert c["resources"]["requests"] and c["resources"]["limits"], name
            # the API server refuses a longer port name; helm lint does not check it
            assert all(len(p["name"]) <= 15 for p in c.get("ports", [])), name


def test_each_build_runs_one_worker_per_declared_queue_with_its_identity():
    workers = {
        o["metadata"]["name"]: o
        for o in render()
        if o["kind"] == "Deployment" and "kp.profile" in o["metadata"]["labels"]
    }
    expected = {
        f"kp-{version}-{queue}-20261211000000"
        for version, queues in {
            "paper-pdf-1": ["orchestration", "inference", "vlm", "summary", "d3"],
            "markdown-1": ["orchestration", "inference", "vlm", "summary"],
        }.items()
        for queue in queues
    }
    assert set(workers) == expected
    for name, o in workers.items():
        labels = o["spec"]["template"]["metadata"]["labels"]
        (container,) = o["spec"]["template"]["spec"]["containers"]
        variables = env(container)
        assert variables["TEMPORAL_DEPLOYMENT_NAME"]["value"] == labels["kp.profile"]
        assert variables["TEMPORAL_WORKER_BUILD_ID"]["value"] == labels["kp.build"]
        assert container["command"][:4] == ["kp-canonicalization", "worker", "--queue",
                                            labels["kp.queue"]]  # fmt: skip
        # A model service's URL and Secret, and the report token, reach only their own worker.
        queue = labels["kp.queue"]
        for service in ("VLM", "SUMMARY", "D3"):
            assert (f"KP_{service}_BASE_URL" in variables) == (queue == service.lower()), name
            assert (f"KP_{service}_HEADERS" in variables) == (queue == service.lower()), name
            assert f"KP_{service}_API_KEY" not in variables, name  # removed (#574)
        assert ("KP_ADMISSION_TOKEN" in variables) == (queue == "orchestration"), name


def test_a_model_service_secret_is_read_only_for_its_headers():
    """#574: the Secret's api-key is read by nothing; the example values name a Secret for each
    service, so the render below has their references."""
    done = helm("template", "kp", str(CHART), "-f", str(EXAMPLE))
    assert done.returncode == 0, done.stderr
    assert "api-key" not in done.stdout and "_API_KEY" not in done.stdout
    refs = [
        (e["name"], e["valueFrom"]["secretKeyRef"])
        for o in yaml.safe_load_all(done.stdout)
        if o and o["kind"] == "Deployment" and "kp.queue" in o["metadata"]["labels"]
        for e in o["spec"]["template"]["spec"]["containers"][0].get("env", [])
        if e["name"].endswith("_HEADERS")
    ]
    assert {(n, r["name"], r["key"]) for n, r in refs} == {
        ("KP_VLM_HEADERS", "kp-vlm", "headers"),
        ("KP_SUMMARY_HEADERS", "kp-summary", "headers"),
        ("KP_D3_HEADERS", "kp-d3", "headers"),
    }


def test_settings_reach_only_the_workers_of_their_version():
    objects = render("--set-json", 'profiles.markdown-1.settings={"preflight":{"max_bytes":1}}')
    for o in objects:
        labels = o["metadata"].get("labels", {})
        if o["kind"] == "Deployment" and "kp.profile" in labels:
            (container,) = o["spec"]["template"]["spec"]["containers"]
            setting = env(container).get("KP_CANONICALIZATION_SETTINGS")
            if labels["kp.profile"] == "markdown-1":
                assert setting and json.loads(setting["value"]) == {"preflight": {"max_bytes": 1}}
            else:
                assert setting is None


def models_by_worker(*sets: str) -> dict[tuple[str, str], dict[str, str]]:
    """(version, queue) -> the KP_<SERVICE>_MODEL variables of that worker."""
    found = {}
    for o in render(*sets):
        labels = o["metadata"].get("labels", {})
        if o["kind"] == "Deployment" and "kp.profile" in labels:
            (container,) = o["spec"]["template"]["spec"]["containers"]
            found[labels["kp.profile"], labels["kp.queue"]] = {
                name: e["value"] for name, e in env(container).items() if name.endswith("_MODEL")
            }
    return found


def test_a_model_name_reaches_only_its_versions_worker_of_its_queue():
    """#562: profiles.<version>.models.<queue> becomes KP_<SERVICE>_MODEL of that one worker."""
    assert all(v == {} for v in models_by_worker().values())  # the plain example sets none

    pdf_only = models_by_worker(
        "--set", "profiles.paper-pdf-1.models.vlm=<served vlm name>",
        "--set", "profiles.paper-pdf-1.models.summary=<served summary name>",
        "--set", "profiles.paper-pdf-1.models.d3=<served d3 name>",
    )  # fmt: skip
    expected = {
        ("paper-pdf-1", "vlm"): {"KP_VLM_MODEL": "<served vlm name>"},
        ("paper-pdf-1", "summary"): {"KP_SUMMARY_MODEL": "<served summary name>"},
        ("paper-pdf-1", "d3"): {"KP_D3_MODEL": "<served d3 name>"},
    }
    assert pdf_only == {key: expected.get(key, {}) for key in pdf_only}

    both = models_by_worker(
        "--set", "profiles.paper-pdf-1.models.vlm=<served vlm name>",
        "--set", "profiles.markdown-1.models.vlm=<next vlm name>",
        "--set", "profiles.markdown-1.models.summary=",  # empty: as if unset
    )  # fmt: skip
    assert {key: v for key, v in both.items() if v} == {
        ("paper-pdf-1", "vlm"): {"KP_VLM_MODEL": "<served vlm name>"},
        ("markdown-1", "vlm"): {"KP_VLM_MODEL": "<next vlm name>"},
    }


def test_adoption_takes_each_versions_queues_from_its_profiles_entry():
    (config,) = [o for o in render() if o["metadata"]["name"] == "kp-admission"]
    adoption = json.loads(config["data"]["KP_ADOPTION"])
    assert adoption["text/markdown"]["queues"] == ["orchestration", "inference", "vlm", "summary"]
    pdf = ["orchestration", "inference", "vlm", "summary", "d3"]
    assert adoption["application/pdf"]["queues"] == pdf


def test_the_example_queues_are_the_bundled_profile_files_queues():
    """Nothing else checks that a profiles entry copies its file's queues (#137, 2026-12-05)."""
    example = yaml.safe_load(EXAMPLE.read_text())["profiles"]
    for deployment, entry in example.items():
        family, number = deployment.rsplit("-", 1)
        profile = load_profile(PROFILES / f"{family}@{number}.yaml")
        assert entry["queues"] == list(profile.queues), deployment


@pytest.mark.parametrize(
    ("sets", "reason"),
    [
        (
            ["--set", "profiles.paper-pdf-1.current=20261212000000"],
            "profiles.paper-pdf-1.current 20261212000000 is not among its builds",
        ),
        (
            ["--set", "profiles.markdown-1=null"],
            "admission.adoption.text/markdown adopts markdown@1, which has no build in profiles",
        ),
        (
            ["--set", "workers.queues.d3.replicas=0"],
            "profiles.paper-pdf-1 declares the d3 queue, but workers.queues.d3 runs no pod",
        ),
        (
            ["--set", "profiles.paper-pdf-1.models.vlms=<served model name>"],
            "profiles.paper-pdf-1.models.vlms is not a model service: vlm, summary or d3",
        ),
        (
            ["--set", "profiles.markdown-1.models.d3=<served model name>"],
            "profiles.markdown-1.models.d3 names a queue that markdown-1 does not declare",
        ),
        (
            ["--set-json", 'profiles.paper-pdf-1.models=["vlm"]'],
            "profiles.paper-pdf-1.models is not a map of queues to served model names",
        ),
        (
            ["--set-json", 'profiles.paper-pdf-1.models.vlm={"x": "y"}'],
            "profiles.paper-pdf-1.models.vlm is not a string",
        ),
        (
            ["--set-json", 'profiles.paper-pdf-1.models.vlm=["a", "b"]'],
            "profiles.paper-pdf-1.models.vlm is not a string",
        ),
        (
            ["--set-json", "profiles.paper-pdf-1.models.summary=1.10"],  # YAML 1.10 is this number
            "profiles.paper-pdf-1.models.summary is not a string",
        ),
        (
            ["--set", "profiles.paper-pdf-1.models.d3=false"],
            "profiles.paper-pdf-1.models.d3 is not a string",
        ),
    ],
    ids=[
        "current-not-built",
        "adopted-without-build",
        "declared-queue-without-worker",
        "model-of-no-service",
        "model-of-an-undeclared-queue",
        "models-not-a-map",
        "model-a-map",
        "model-a-list",
        "model-a-number",
        "model-false",
    ],
)
def test_the_render_fails_with_the_reason(sets, reason):
    done = helm("template", "kp", str(CHART), "-f", str(EXAMPLE), *sets)
    assert done.returncode != 0
    assert reason in done.stderr


@pytest.mark.parametrize(
    "change",
    [
        "image.admission.tag=20261212000000",
        "admission.jobs.pgOptions=-c lock_timeout=1s",  # only the schema Job reads it
        "podAnnotations.a=b",
    ],
)
def test_a_one_off_job_is_a_new_object_when_its_pod_template_changes(change):
    """A Job's pod template cannot change in place: the sync would fail on it."""

    def jobs(*sets):
        objects = render(*sets)
        return {o["metadata"]["name"]: o["spec"]["template"] for o in objects if o["kind"] == "Job"}

    before, after = jobs(), jobs("--set", change)
    assert len(before) == len(after) == 4
    for name in set(before) & set(after):
        assert before[name] == after[name], name
    assert set(before) != set(after)


@pytest.fixture
def docker_stub(tmp_path) -> dict[str, str]:
    """`docker run ... --env-file F ... check-config` runs this repository's kp-admission."""
    stub = tmp_path / "docker"
    stub.write_text(
        "#!/bin/sh\n"
        'while [ "$1" != --env-file ]; do shift; done\n'
        'while IFS= read -r line; do export "$line"; done < "$2"\n'
        f"exec {sys.executable} -c 'import sys; from kp_admission.cli import main;"
        ' sys.exit(main(["check-config"]))\'\n'
    )
    stub.chmod(0o755)
    return os.environ | {"PATH": f"{tmp_path}:{os.environ['PATH']}"}


def test_check_config_passes_the_example_and_names_a_bad_setting(docker_stub):
    script = str(REPO / "deploy/check-config")
    ok = subprocess.run(
        [script, "kp-admission:any", "-f", str(EXAMPLE)], env=docker_stub, capture_output=True
    )
    assert (ok.returncode, ok.stderr) == (0, b"")
    bad = subprocess.run(
        [
            script,
            "kp-admission:any",
            "-f",
            str(EXAMPLE),
            "--set",
            "admission.sources.km.ordering=x",
        ],
        env=docker_stub,
        capture_output=True,
        text=True,
    )
    assert bad.returncode == 2
    assert bad.stderr.startswith("KP_SOURCES is not valid at km.ordering")


def test_the_sit_dependencies_keep_data_on_volumes_read_secrets_and_run_as_non_root():
    """deploy/sit-dependencies.yaml, the SIT demonstration's PostgreSQL and object store (#541)."""
    text = (REPO / "deploy/sit-dependencies.yaml").read_text()
    objects = [o for o in yaml.safe_load_all(text) if o]
    kinds = {"ConfigMap", "PersistentVolumeClaim", "Deployment", "Service"}
    assert {o["kind"] for o in objects} == kinds
    assert not [o for o in objects if "namespace" in o["metadata"]]  # applied in the platform's
    for name, spec in pods(objects):
        assert spec["securityContext"]["runAsNonRoot"] is True, name
        assert any("persistentVolumeClaim" in v for v in spec["volumes"]), name
        (container,) = spec["containers"]
        assert container["resources"]["requests"] and container["resources"]["limits"], name
        assert not [e for e in container["env"] if "PASSWORD" in e["name"] or "KEY" in e["name"]
                    if "value" in e], name  # fmt: skip


def test_a_migration_can_run_on_the_next_image_before_the_deployments_move():
    """A before-image migration ships only in the new image (guide 6, Admission DB)."""
    objects = render(
        "--set",
        "admission.jobs.migration=0008-handoff-kept-offer.sql",
        "--set",
        "admission.jobs.migrationTag=20261212000000",
    )
    images = {
        name: container["image"]
        for name, spec in pods(objects)
        for container in spec["containers"]
        if container["image"].startswith("<registry>/kp-admission:")
    }
    (migration,) = [name for name in images if name.startswith("kp-migration-")]
    assert images.pop(migration).endswith(":20261212000000")
    assert {image.rsplit(":", 1)[1] for image in images.values()} == {"20261211000000"}
